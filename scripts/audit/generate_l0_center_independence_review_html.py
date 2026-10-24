"""Generate a small offline questionnaire for nine L0 center semantics cases.

This artifact is an annotation aid only.  The nine ranges are a frozen sample
manifest from the signed center-conflict review JSON; they are not production
special cases and are never read by the partitioning engine.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit.analyze_l0_center_conflict_review_outcomes import (  # noqa: E402
    ANNOTATION_REVIEW_SHA256,
)

REVIEW_PATH = ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
ANNOTATION_SOURCE_HTML = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd2400_L0_to_L1_partition_20260829_after_connector.html"
)
OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_center_independence_review_9_20260830.html"
)
ROLE_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_center_independence_role_review_9_20260831.html"
)

PAYLOAD_SCHEMA = "chan_l0_center_independence_review_v1"
EXPORT_SCHEMA = "chan_l0_center_independence_annotations_v1"
ROLE_PAYLOAD_SCHEMA = "chan_l0_center_independence_role_review_v2"
ROLE_EXPORT_SCHEMA = "chan_l0_center_independence_role_annotations_v2"
HTML_SCHEMA = "l0_l1_walk_partition_review_v1"
DOMAIN = (4229, 5717)
CONTEXT_RADIUS = 4

# The generator is bound to the signed review snapshot.  Importing the review
# SHA from the existing analyzer keeps the freeze value single-sourced.
ANNOTATION_SAMPLE_MANIFEST_SHA256 = (
    "163d9b9409f2fd2a9d111560b0be7d4fd6b6e3a7cb582467160d905f68499055"
)
SAMPLE_MANIFEST_SHA256 = ANNOTATION_SAMPLE_MANIFEST_SHA256

# Offline sample manifest.  It is intentionally kept outside production code.
SAMPLE_RANGES = (
    (4308, 4316),
    (5310, 5318),
    (5640, 5646),
    (5190, 5196),
    (4629, 4635),
    (4997, 5003),
    (4328, 4334),
    (4739, 4751),
    (5319, 5325),
)

ANSWER_FIELDS = ("left_center", "right_center", "middle", "final_impact")
ANSWER_VALUES = {
    "left_center": frozenset({"independent", "extension", "uncertain"}),
    "right_center": frozenset({"independent", "extension", "uncertain"}),
    "middle": frozenset(
        {"leave", "independent_connector", "center_extension", "uncertain"}
    ),
    "final_impact": frozenset({"impact", "no_impact", "only_new_extreme"}),
}

ROLE_VALUES = frozenset(
    {
        "center_member",
        "center_extension",
        "connector",
        "leave",
        "other",
        "uncertain",
        "unmarked",
    }
)
ROLE_CENTER_VALUES = frozenset({"center_member", "center_extension"})


@dataclass(frozen=True)
class RoleReviewUiConfig:
    """Configuration for the reusable offline role-review UI.

    The template is deliberately data-only: a caller supplies a payload
    validator and the names used by the embedded strict import/export
    contract.  The legacy nine-case renderer uses this same configuration
    surface, so adding a second review tool does not require another copied
    HTML template.
    """

    title: str
    payload_schema: str
    export_schema: str
    domain: tuple[int, int]
    case_count: int
    storage_namespace: str
    download_filename: str
    source_sha_field: str
    source_display_field: str
    role_values: tuple[str, ...] = tuple(sorted(ROLE_VALUES))
    center_role_values: tuple[str, ...] = tuple(sorted(ROLE_CENTER_VALUES))
    annotation_keys: tuple[str, ...] = (
        "case_id",
        "range",
        "scope",
        "segment_roles",
        "manual_centers",
        "boundary_after_segment_indices",
        "walk_ranges",
        "explanation",
        "timestamp",
    )
    structure_judgements: tuple[str, ...] = ()
    require_valid_walks: bool = False
    exact_walk_count: int | None = None
    exact_boundary_count: int | None = None
    require_center_within_walks: bool = False
    full_confirmation_validation: bool = False
    structure_judgement_control: str = ""
    payload_validator: Callable[[Mapping[str, Any]], None] | None = None
    document_validator: Callable[[Mapping[str, Any], Mapping[str, Any]], dict[str, Any]] | None = None

    @property
    def require_structure_judgement(self) -> bool:
        return bool(self.structure_judgements)


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _manifest_hash(manifest: Iterable[Mapping[str, Any]]) -> str:
    ordered = sorted(
        (dict(item) for item in manifest),
        key=lambda item: str(item.get("case_id")),
    )
    return hashlib.sha256(_canonical_json(ordered)).hexdigest()


def _float(value: Any) -> float | None:
    return None if value is None else float(value)


def _segment_view(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "global_idx": int(row["global_idx"]),
        "t1": str(row.get("t1") or ""),
        "t2": str(row.get("t2") or ""),
        "p1": _float(row.get("p1")),
        "p2": _float(row.get("p2")),
        "low": _float(row.get("low")),
        "high": _float(row.get("high")),
        "direction": str(row.get("direction") or ""),
        "is_sure": row.get("is_sure"),
    }


def _center_view(center: Mapping[str, Any]) -> dict[str, Any]:
    members = [int(value) for value in center.get("member_global_indices") or []]
    return {
        "center_id": int(center["center_id"]),
        "start_seg_idx": int(center["start_seg_idx"]),
        "end_seg_idx": int(center["end_seg_idx"]),
        "member_global_indices": members,
        "connector_global_indices": [
            int(value) for value in center.get("connector_global_indices") or []
        ],
        "leave_global_indices": [
            int(value) for value in center.get("leave_global_indices") or []
        ],
        "count": int(center.get("count") or len(members)),
        "dd": float(center["dd"]),
        "gg": float(center["gg"]),
        "dd_gg": {"dd": float(center["dd"]), "gg": float(center["gg"])},
    }


def _clipped_boundary(
    unit: Mapping[str, Any],
    *,
    context_start: int,
    context_end: int,
) -> dict[str, Any] | None:
    if str(unit.get("unit_type") or "") != "walk":
        return None
    try:
        start = int(unit["global_start"])
        end = int(unit["global_end"])
    except (KeyError, TypeError, ValueError):
        return None
    if not context_start <= end <= context_end:
        return None
    return {
        "algorithm_unit_id": int(unit.get("final_unit_id") or 0),
        "endpoint_global_idx": end,
        "global_start": max(start, context_start),
        "global_end": min(end, context_end),
        "source_layer": str(unit.get("source_layer") or ""),
        "direction": str(unit.get("direction") or ""),
        "segment_count": int(unit.get("segment_count") or max(0, end - start + 1)),
        "status": str(unit.get("status") or ""),
        "audit_status": str(unit.get("audit_status") or ""),
        "audit_issue_types": [str(value) for value in unit.get("audit_issue_types") or []],
        "projects_to_formal_l1": bool(unit.get("projects_to_formal_l1")),
    }


def _case_manifest(case: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "case_id": str(case["case_id"]),
        "range": [int(value) for value in case["main_range"]],
        "original_choice": case.get("original_choice"),
        "centers": [
            {
                "center_id": int(center["center_id"]),
                "start_seg_idx": int(center["start_seg_idx"]),
                "end_seg_idx": int(center["end_seg_idx"]),
                "member_global_indices": [
                    int(value) for value in center.get("member_global_indices") or []
                ],
                "connector_global_indices": [
                    int(value)
                    for value in center.get("connector_global_indices") or []
                ],
                "leave_global_indices": [
                    int(value) for value in center.get("leave_global_indices") or []
                ],
                "count": int(center["count"]),
                "dd": float(center["dd"]),
                "gg": float(center["gg"]),
            }
            for center in case.get("centers") or []
        ],
        "connector_global_indices": [
            int(value) for value in case.get("connector_global_indices") or []
        ],
        "leave_global_indices": [
            int(value) for value in case.get("leave_global_indices") or []
        ],
        "mechanical_boundaries": [dict(value) for value in case.get("mechanical_boundaries") or []],
    }


def _build_payload() -> dict[str, Any]:
    review_sha256 = _sha256(REVIEW_PATH)
    if review_sha256 != ANNOTATION_REVIEW_SHA256:
        raise ValueError("review bytes未匹配冻结annotation snapshot")
    review = _load_json(REVIEW_PATH)
    if review.get("schema_version") != "chan_l0_center_conflict_manual_review_v1":
        raise ValueError("signed review schema_version不匹配")
    review_source = review.get("source")
    if not isinstance(review_source, Mapping):
        raise ValueError("signed review source缺失")
    if review_source.get("domain") != list(DOMAIN):
        raise ValueError("signed review domain不匹配")
    html_sha256 = _sha256(ANNOTATION_SOURCE_HTML)
    if review_source.get("html_sha256") != html_sha256:
        raise ValueError("annotation HTML hash与signed review不匹配")

    from scripts.audit.analyze_l0_center_conflict_review_outcomes import (  # noqa: PLC0415
        load_html_payload,
    )

    mechanical_payload = load_html_payload(ANNOTATION_SOURCE_HTML)
    if mechanical_payload.get("schema_version") != HTML_SCHEMA:
        raise ValueError("annotation HTML schema_version不匹配")
    mechanical_source = mechanical_payload.get("source")
    if not isinstance(mechanical_source, Mapping):
        raise ValueError("annotation HTML source缺失")
    raw_domain = mechanical_source.get("global_idx_range")
    if (
        not isinstance(raw_domain, list)
        or len(raw_domain) != 2
        or int(raw_domain[0]) > DOMAIN[0]
        or int(raw_domain[1]) < DOMAIN[1]
    ):
        raise ValueError("annotation HTML domain未覆盖review domain")
    source_rows = {
        int(row["global_idx"]): row
        for row in mechanical_payload.get("l0") or []
        if isinstance(row, Mapping)
    }
    units = [
        dict(unit)
        for unit in mechanical_payload.get("units") or []
        if isinstance(unit, Mapping)
    ]
    cases_by_range = {
        tuple(int(value) for value in case.get("range") or []): case
        for case in review.get("cases") or []
        if isinstance(case, Mapping)
    }
    sample_ranges = set(SAMPLE_RANGES)
    if not sample_ranges.issubset(cases_by_range):
        raise ValueError("signed review缺少9例样本范围")

    display_cases: list[dict[str, Any]] = []
    for main_start, main_end in SAMPLE_RANGES:
        review_case = cases_by_range[(main_start, main_end)]
        context_start = max(DOMAIN[0], main_start - CONTEXT_RADIUS)
        context_end = min(DOMAIN[1], main_end + CONTEXT_RADIUS)
        context_rows = []
        for index in range(context_start, context_end + 1):
            if index not in source_rows:
                raise ValueError(f"annotation HTML缺少seg {index}")
            context_rows.append(_segment_view(source_rows[index]))
        centers = [_center_view(center) for center in review_case.get("centers") or []]
        if len(centers) != 2:
            raise ValueError(f"{main_start}-{main_end}必须恰有两个detector center")
        mechanical_boundaries = sorted(
            (
                boundary
                for unit in units
                if (boundary := _clipped_boundary(
                    unit,
                    context_start=context_start,
                    context_end=context_end,
                ))
            ),
            key=lambda value: (
                int(value["endpoint_global_idx"]),
                int(value["algorithm_unit_id"]),
            ),
        )
        display_case = {
            "case_id": str(review_case["case_id"]),
            "main_range": [main_start, main_end],
            "context_range": [context_start, context_end],
            "segments": context_rows,
            "centers": centers,
            "connector_global_indices": [
                int(value) for value in review_case.get("connector_global_indices") or []
            ],
            "leave_global_indices": [
                int(value) for value in review_case.get("leave_global_indices") or []
            ],
            "mechanical_boundaries": mechanical_boundaries,
            "source_layers": sorted(
                {
                    str(value["source_layer"])
                    for value in mechanical_boundaries
                    if value.get("source_layer")
                }
            ),
            "original_choice": review_case.get("choice"),
            "original_issues": [
                dict(value) for value in review_case.get("original_issues") or []
            ],
        }
        display_cases.append(display_case)

    manifest = [_case_manifest(case) for case in display_cases]
    manifest_sha256 = _manifest_hash(manifest)
    if manifest_sha256 != ANNOTATION_SAMPLE_MANIFEST_SHA256:
        raise ValueError("9例sample manifest未匹配冻结snapshot")
    source = {
        "review_json": REVIEW_PATH.relative_to(ROOT).as_posix(),
        "annotation_source_html": ANNOTATION_SOURCE_HTML.relative_to(ROOT).as_posix(),
        "review_sha256": review_sha256,
        "manual_sha256": str(review_source.get("manual_sha256") or ""),
        "html_sha256": html_sha256,
        "review_fingerprint": str(review_source.get("fingerprint") or ""),
        "review_schema_version": str(review.get("schema_version") or ""),
        "annotation_html_schema_version": str(mechanical_payload.get("schema_version") or ""),
        "annotation_html_domain": [int(raw_domain[0]), int(raw_domain[1])],
        "review_domain": list(DOMAIN),
        "context_radius": CONTEXT_RADIUS,
    }
    storage_material = (
        f"{review_sha256}:{html_sha256}:{manifest_sha256}:{DOMAIN[0]}:{DOMAIN[1]}"
    ).encode("utf-8")
    storage_fingerprint = hashlib.sha256(storage_material).hexdigest()[:24]
    return {
        "schema_version": PAYLOAD_SCHEMA,
        "export_schema_version": EXPORT_SCHEMA,
        "title": "XAUUSD L0 中枢独立性语义复核（9例）",
        "symbol": "XAUUSD",
        "base_level": "L0",
        "domain": list(DOMAIN),
        "context_radius": CONTEXT_RADIUS,
        "storage_fingerprint": storage_fingerprint,
        "source": source,
        "case_immutable_manifest": manifest,
        "case_immutable_manifest_sha256": manifest_sha256,
        "rules": {
            "sample_role": "offline semantic questionnaire only; not production special cases",
            "center_members": "two detector centers from the signed review case",
            "connector_leave": "display/provenance from the signed review; not a production decision",
            "dd_gg": "display explicit center DD/GG from the signed review",
        },
        "progress": {
            "total_cases": len(display_cases),
            "reviewed_cases": 0,
            "unreviewed_cases": len(display_cases),
            "complete": False,
        },
        "cases": display_cases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _expected_manifest(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    value = payload.get("case_immutable_manifest")
    if not isinstance(value, list):
        raise ValueError("case_immutable_manifest缺失")
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _validate_frozen_payload(payload: Mapping[str, Any]) -> None:
    """Reject payloads that are merely self-consistent but not this snapshot."""

    if payload.get("schema_version") != PAYLOAD_SCHEMA:
        raise ValueError("payload schema_version不匹配")
    source = payload.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("payload source缺失")
    if source.get("review_sha256") != ANNOTATION_REVIEW_SHA256:
        raise ValueError("payload review SHA未匹配冻结annotation snapshot")
    cases = payload.get("cases")
    if not isinstance(cases, list) or len(cases) != len(SAMPLE_RANGES):
        raise ValueError("payload必须包含冻结的9例")
    case_ranges = {
        tuple(case.get("main_range") or [])
        for case in cases
        if isinstance(case, Mapping)
    }
    if case_ranges != set(SAMPLE_RANGES):
        raise ValueError("payload 9例样本范围未匹配冻结manifest")
    manifest = _expected_manifest(payload)
    manifest_sha256 = payload.get("case_immutable_manifest_sha256")
    if manifest_sha256 != ANNOTATION_SAMPLE_MANIFEST_SHA256:
        raise ValueError("payload sample manifest SHA未匹配冻结snapshot")
    if len(manifest) != len(SAMPLE_RANGES) or _manifest_hash(manifest) != manifest_sha256:
        raise ValueError("payload sample manifest无效")


def _strict_answer(value: Any, field: str) -> bool:
    return value is None or (isinstance(value, str) and value in ANSWER_VALUES[field])


def make_annotation_document(
    payload: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the strict export object used by the browser and tests."""

    _validate_frozen_payload(payload)
    cases = payload.get("cases")
    if not isinstance(cases, list) or len(cases) != len(SAMPLE_RANGES):
        raise ValueError("payload必须包含9例")
    supplied = {str(row.get("case_id")): row for row in rows or []}
    output_cases = []
    for case in cases:
        row = supplied.get(str(case["case_id"]), {})
        answers = row.get("answers") if isinstance(row, Mapping) else None
        answers = answers if isinstance(answers, Mapping) else {}
        normalized_answers = {
            field: answers.get(field) for field in ANSWER_FIELDS
        }
        for field, value in normalized_answers.items():
            if not _strict_answer(value, field):
                raise ValueError(f"{case['case_id']} {field}答案无效")
        note = row.get("note", "") if isinstance(row, Mapping) else ""
        timestamp = row.get("timestamp") if isinstance(row, Mapping) else None
        if not isinstance(note, str) or len(note) > 4000:
            raise ValueError("note无效")
        if timestamp is not None and not isinstance(timestamp, str):
            raise ValueError("timestamp无效")
        output_cases.append(
            {
                "case_id": str(case["case_id"]),
                "range": [int(value) for value in case["main_range"]],
                "answers": normalized_answers,
                "note": note,
                "timestamp": timestamp,
            }
        )
    reviewed = sum(
        all(row["answers"][field] is not None for field in ANSWER_FIELDS)
        for row in output_cases
    )
    return {
        "schema_version": EXPORT_SCHEMA,
        "source": dict(payload["source"]),
        "case_immutable_manifest": _expected_manifest(payload),
        "case_immutable_manifest_sha256": str(payload["case_immutable_manifest_sha256"]),
        "progress": {
            "total_cases": len(output_cases),
            "reviewed_cases": reviewed,
            "unreviewed_cases": len(output_cases) - reviewed,
            "complete": reviewed == len(output_cases),
        },
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "cases": output_cases,
    }


def validate_annotation_document(
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Strict Python mirror of the browser import contract."""

    _validate_frozen_payload(payload)
    if set(document) != {
        "schema_version",
        "source",
        "case_immutable_manifest",
        "case_immutable_manifest_sha256",
        "progress",
        "exported_at",
        "cases",
    }:
        raise ValueError("导出JSON顶层字段不匹配")
    if document.get("schema_version") != EXPORT_SCHEMA:
        raise ValueError("导出JSON schema_version不匹配")
    if document.get("source") != payload.get("source"):
        raise ValueError("导出JSON source hash不匹配")
    manifest = _expected_manifest(payload)
    if document.get("case_immutable_manifest") != manifest:
        raise ValueError("case immutable manifest被修改")
    expected_manifest_sha = str(payload.get("case_immutable_manifest_sha256") or "")
    if document.get("case_immutable_manifest_sha256") != expected_manifest_sha:
        raise ValueError("case immutable manifest hash不匹配")
    if _manifest_hash(manifest) != expected_manifest_sha:
        raise ValueError("payload case immutable manifest hash无效")
    cases = document.get("cases")
    expected_cases = payload.get("cases")
    if not isinstance(cases, list) or not isinstance(expected_cases, list) or len(cases) != 9:
        raise ValueError("导出JSON必须完整包含9例")
    expected_by_id = {str(case["case_id"]): case for case in expected_cases}
    seen: set[str] = set()
    for row in cases:
        if not isinstance(row, Mapping):
            raise ValueError("导出case不是对象")
        if set(row) != {"case_id", "range", "answers", "note", "timestamp"}:
            raise ValueError("导出case字段不匹配")
        case_id = row.get("case_id")
        if not isinstance(case_id, str) or case_id in seen or case_id not in expected_by_id:
            raise ValueError("导出case集合不完整或重复")
        seen.add(case_id)
        expected = expected_by_id[case_id]
        if row.get("range") != expected.get("main_range"):
            raise ValueError(f"{case_id} range被修改")
        answers = row.get("answers")
        if not isinstance(answers, Mapping) or set(answers) != set(ANSWER_FIELDS):
            raise ValueError(f"{case_id} answers字段不匹配")
        for field in ANSWER_FIELDS:
            if not _strict_answer(answers.get(field), field):
                raise ValueError(f"{case_id} {field}答案无效")
        if not isinstance(row.get("note"), str) or len(row["note"]) > 4000:
            raise ValueError(f"{case_id} note无效")
        if row.get("timestamp") is not None and not isinstance(row["timestamp"], str):
            raise ValueError(f"{case_id} timestamp无效")
    if seen != set(expected_by_id):
        raise ValueError("导出case集合不完整")
    progress = document.get("progress")
    if not isinstance(progress, Mapping) or set(progress) != {
        "total_cases",
        "reviewed_cases",
        "unreviewed_cases",
        "complete",
    }:
        raise ValueError("progress字段不匹配")
    reviewed = sum(
        all(row["answers"][field] is not None for field in ANSWER_FIELDS)
        for row in cases
    )
    if progress != {
        "total_cases": 9,
        "reviewed_cases": reviewed,
        "unreviewed_cases": 9 - reviewed,
        "complete": reviewed == 9,
    }:
        raise ValueError("progress与9例标注不一致")
    if not isinstance(document.get("exported_at"), str):
        raise ValueError("exported_at无效")
    return dict(document)


HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>XAUUSD L0 中枢独立性语义复核（9例）</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#2a4861;--text:#e7f0f8;--muted:#9db2c4;--manual:#fbbf24;--center:#68e8f9;--connector:#f59e0b;--leave:#c084fc;--algo:#60a5fa;--bad:#ff8d9c;--ok:#67e8a4}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:"Times New Roman",KaiTi,"楷体",serif}button,input,select,textarea{font:14px "Times New Roman",KaiTi,"楷体",serif;background:#102438;color:var(--text);border:1px solid #365a76;border-radius:7px;padding:6px 8px}button{cursor:pointer}button:hover{border-color:#9bc7e8}header{position:sticky;top:0;z-index:10;background:#081522f2;border-bottom:1px solid var(--line);padding:10px 14px}h1{font-size:20px;margin:0 0 8px}.toolbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.toolbar label{white-space:nowrap}.grow{flex:1}.saved{color:var(--muted);font-size:12px}.primary{border-color:var(--manual);color:var(--manual)}main{padding:12px 14px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;margin-bottom:10px}.casebar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.num,svg text,.label-count{font-family:"Times New Roman",serif}.hint,.legend{font-size:12px;color:var(--muted);line-height:1.55;margin-top:7px}.legend{display:flex;gap:14px;flex-wrap:wrap}.sw{display:inline-block;width:18px;height:4px;vertical-align:3px;margin-right:4px}#viewport{width:100%;height:min(65vh,650px);min-height:400px;overflow-x:auto;overflow-y:hidden;background:#06131f;border-radius:8px;cursor:grab}#viewport.dragging{cursor:grabbing}#chart{display:block;height:100%;min-height:400px}.bottom{display:grid;grid-template-columns:minmax(290px,390px) 1fr;gap:10px}.summary{line-height:1.65}.summary b{color:#dceeff}.answers{display:grid;gap:10px}.answer-group{border:1px solid #28455d;border-radius:8px;padding:8px}.answer-title{font-weight:700;margin-bottom:6px}.choices{display:flex;gap:6px;flex-wrap:wrap}.choices button.active{border-color:var(--manual);color:var(--manual);box-shadow:0 0 0 1px var(--manual) inset}.answers textarea{width:100%;min-height:65px;resize:vertical}.error{color:var(--bad)!important}.ok{color:var(--ok)!important}@media(max-width:900px){.bottom{grid-template-columns:1fr}#viewport{height:58vh}}
</style>
</head>
<body>
<header>
  <h1>XAUUSD L0 中枢独立性语义复核（9例）</h1>
  <div class="toolbar">
    <button id="prevCase">上一例</button><button id="nextCase">下一例</button>
    <label>跳转 <input id="caseJump" size="16" placeholder="case id / 范围"></label><button id="jumpCase">跳转</button>
    <label>缩放 <input id="zoom" type="range" min="8" max="90" value="28" step="1"></label><button id="zoomOut">缩小</button><button id="zoomIn">放大</button><button id="fit">适合窗口</button>
    <label><input id="prices" type="checkbox" checked> 显示端点价格</label><label><input id="segIds" type="checkbox" checked> 显示 seg 序号</label>
    <span class="grow"></span><span id="priceLabelCount" class="label-count">价格标签 0</span><span id="segLabelCount" class="label-count">序号标签 0</span><span id="progress" class="label-count">已完成 0/9</span><span id="saved" class="saved"></span>
    <button id="exportReview" class="primary">导出问卷结果</button><label>导入结果<input id="importReview" type="file" accept="application/json" hidden></label>
  </div>
</header>
<main>
  <section class="panel">
    <div id="casebar" class="casebar"></div>
    <div id="viewport"><svg id="chart" aria-label="L0 中枢独立性语义复核走势图"></svg></div>
    <div class="hint">主范围逐段显示，左右各显示最多4个上下文 seg。滚轮缩放，按住图面拖动，横向滚动条移动。图中两个 detector center 的成员、DD/GG、connector/leave 和机械边界仅用于语义复核，不改变生产划分。</div>
    <div class="legend"><span><i class="sw" style="background:#8aa5bb"></i>L0 seg</span><span><i class="sw" style="background:#68e8f9"></i>center成员</span><span><i class="sw" style="background:#f59e0b"></i>connector</span><span><i class="sw" style="background:#c084fc"></i>leave</span><span><i class="sw" style="background:#60a5fa"></i>机械边界</span><span><i class="sw" style="background:#fbbf24"></i>DD/GG</span></div>
  </section>
  <section class="bottom">
    <div class="panel summary" id="summary"></div>
    <div class="panel answers">
      <div class="answer-group"><div class="answer-title">左中枢语义</div><div class="choices" data-choice-group="left_center"><button data-value="independent">独立</button><button data-value="extension">前走势延伸</button><button data-value="uncertain">不确定</button></div></div>
      <div class="answer-group"><div class="answer-title">右中枢语义</div><div class="choices" data-choice-group="right_center"><button data-value="independent">独立</button><button data-value="extension">前走势延伸</button><button data-value="uncertain">不确定</button></div></div>
      <div class="answer-group"><div class="answer-title">中间走势语义</div><div class="choices" data-choice-group="middle"><button data-value="leave">离开</button><button data-value="independent_connector">独立连接走势</button><button data-value="center_extension">中枢延伸成员</button><button data-value="uncertain">不确定</button></div></div>
      <div class="answer-group"><div class="answer-title">最终推进影响</div><div class="choices" data-choice-group="final_impact"><button data-value="impact">影响</button><button data-value="no_impact">不影响</button><button data-value="only_new_extreme">仅需创新高低</button></div></div>
      <label>备注<textarea id="note" placeholder="记录你对两个中枢独立性、中间走势和推进影响的依据"></textarea></label>
      <div id="annotationStatus" class="hint"></div>
    </div>
  </section>
</main>
<!-- REVIEW_DATA_NOT_USED_AS_PRODUCTION_INPUT -->
<script id="review-data" type="application/json">__PAYLOAD__</script>
<script>
const data=JSON.parse(document.getElementById('review-data').textContent);
const NS='http://www.w3.org/2000/svg';const $=id=>document.getElementById(id);const PAYLOAD_SCHEMA='chan_l0_center_independence_review_v1';const EXPORT_SCHEMA='chan_l0_center_independence_annotations_v1';const ANSWER_FIELDS=['left_center','right_center','middle','final_impact'];const ANSWER_VALUES={left_center:new Set(['independent','extension','uncertain']),right_center:new Set(['independent','extension','uncertain']),middle:new Set(['leave','independent_connector','center_extension','uncertain']),final_impact:new Set(['impact','no_impact','only_new_extreme'])};const cases=data.cases||[];const caseById=new Map(cases.map(item=>[item.case_id,item]));const storageKey='chan_l0_center_independence_v1_'+data.storage_fingerprint;let currentIndex=0;let zoomPx=28;let dragging=false;let dragX=0;let scrollStart=0;let moved=false;
function strictInteger(value){return typeof value==='number'&&Number.isSafeInteger(value)}
function isRecord(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)}
function safeText(value){return typeof value==='string'?value:''}
function same(a,b){if(a===b)return true;if(typeof a!==typeof b||a===null||b===null)return false;if(Array.isArray(a)){return Array.isArray(b)&&a.length===b.length&&a.every((value,index)=>same(value,b[index]))}if(isRecord(a)&&isRecord(b)){const ak=Object.keys(a).sort(),bk=Object.keys(b).sort();return same(ak,bk)&&ak.every(key=>same(a[key],b[key]))}return false}
function emptyAnswers(){return {left_center:null,right_center:null,middle:null,final_impact:null}}
let annotations=new Map(cases.map(item=>[item.case_id,{answers:emptyAnswers(),note:'',timestamp:null}]));
function exactKeys(object,keys){return isRecord(object)&&same(Object.keys(object).sort(),keys.slice().sort())}
function makeExportCase(item,row){return {case_id:item.case_id,range:[item.main_range[0],item.main_range[1]],answers:{left_center:row.answers.left_center,right_center:row.answers.right_center,middle:row.answers.middle,final_impact:row.answers.final_impact},note:row.note,timestamp:row.timestamp}}
function makeDocument(){const rows=cases.map(item=>makeExportCase(item,annotations.get(item.case_id)));const reviewed=rows.filter(row=>ANSWER_FIELDS.every(field=>row.answers[field]!==null)).length;return {schema_version:EXPORT_SCHEMA,source:data.source,case_immutable_manifest:data.case_immutable_manifest,case_immutable_manifest_sha256:data.case_immutable_manifest_sha256,progress:{total_cases:rows.length,reviewed_cases:reviewed,unreviewed_cases:rows.length-reviewed,complete:reviewed===rows.length},exported_at:new Date().toISOString(),cases:rows}}
function validateReviewObject(object){if(!exactKeys(object,['schema_version','source','case_immutable_manifest','case_immutable_manifest_sha256','progress','exported_at','cases']))throw new Error('导出JSON顶层字段不匹配');if(object.schema_version!==EXPORT_SCHEMA)throw new Error('schema_version不匹配');if(!same(object.source,data.source))throw new Error('annotation source hash不匹配');if(object.case_immutable_manifest_sha256!==data.case_immutable_manifest_sha256||!same(object.case_immutable_manifest,data.case_immutable_manifest))throw new Error('case immutable manifest不匹配');if(!isRecord(object.progress)||!exactKeys(object.progress,['total_cases','reviewed_cases','unreviewed_cases','complete'])||!strictInteger(object.progress.total_cases)||!strictInteger(object.progress.reviewed_cases)||!strictInteger(object.progress.unreviewed_cases)||typeof object.progress.complete!=='boolean')throw new Error('progress字段无效');if(typeof object.exported_at!=='string'||!Array.isArray(object.cases)||object.cases.length!==cases.length)throw new Error('必须完整包含9例');const seen=new Set();for(const row of object.cases){if(!exactKeys(row,['case_id','range','answers','note','timestamp'])||typeof row.case_id!=='string'||seen.has(row.case_id)||!caseById.has(row.case_id))throw new Error('存在未知或重复case');seen.add(row.case_id);const expected=caseById.get(row.case_id);if(!Array.isArray(row.range)||row.range.length!==2||!strictInteger(row.range[0])||!strictInteger(row.range[1])||row.range[0]!==expected.main_range[0]||row.range[1]!==expected.main_range[1])throw new Error('case range不匹配');if(!exactKeys(row.answers,ANSWER_FIELDS))throw new Error('answers字段不匹配');for(const field of ANSWER_FIELDS){const value=row.answers[field];if(value!==null&&(typeof value!=='string'||!ANSWER_VALUES[field].has(value)))throw new Error('答案值无效')}if(typeof row.note!=='string'||row.note.length>4000)throw new Error('备注无效');if(row.timestamp!==null&&typeof row.timestamp!=='string')throw new Error('timestamp无效')}if(seen.size!==cases.length)throw new Error('case集合不完整');const reviewed=object.cases.filter(row=>ANSWER_FIELDS.every(field=>row.answers[field]!==null)).length;if(object.progress.total_cases!==cases.length||object.progress.reviewed_cases!==reviewed||object.progress.unreviewed_cases!==cases.length-reviewed||object.progress.complete!==(reviewed===cases.length))throw new Error('progress与case标注不一致');return object}
function applyDocument(object){validateReviewObject(object);annotations=new Map(object.cases.map(row=>[row.case_id,{answers:{left_center:row.answers.left_center,right_center:row.answers.right_center,middle:row.answers.middle,final_impact:row.answers.final_impact},note:row.note,timestamp:row.timestamp}]))}
function save(){try{const document=makeDocument();validateReviewObject(document);localStorage.setItem(storageKey,JSON.stringify(document));$('saved').textContent='已保存 '+new Date().toLocaleTimeString();updateProgress()}catch(error){showError('保存失败：'+safeText(error&&error.message))}}
function load(){try{const raw=localStorage.getItem(storageKey);if(raw)applyDocument(JSON.parse(raw))}catch(error){showError('本地标注已拒绝：'+safeText(error&&error.message))}}
function showError(message){$('annotationStatus').textContent=message;$('saved').textContent='结果已拒绝'}
function currentCase(){return cases[currentIndex]||null}
function svgEl(name,attrs,text){const node=document.createElementNS(NS,name);for(const [key,value] of Object.entries(attrs||{}))node.setAttribute(key,String(value));if(text!==undefined)node.textContent=String(text);return node}
function draw(){const item=currentCase();if(!item)return;const viewport=$('viewport'),svg=$('chart'),rows=item.segments||[],start=item.context_range[0],end=item.context_range[1],mainStart=item.main_range[0],mainEnd=item.main_range[1],x0=60,width=Math.max(viewport.clientWidth-12,Math.round((end-start+1)*zoomPx+120)),height=Math.max(400,viewport.clientHeight||520);svg.setAttribute('width',width);svg.setAttribute('height',height);svg.style.width=width+'px';svg.style.height=height+'px';svg.replaceChildren();const prices=rows.flatMap(row=>[row.p1,row.p2,row.low,row.high]).filter(value=>typeof value==='number'&&Number.isFinite(value));let lo=Math.min(...prices),hi=Math.max(...prices);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;const top=34,bottom=70,x=index=>x0+(index-start)*zoomPx,y=price=>top+(hi-price)/(hi-lo)*(height-top-bottom),rowMap=new Map(rows.map(row=>[row.global_idx,row]));const roleConnector=new Set(item.connector_global_indices||[]),roleLeave=new Set(item.leave_global_indices||[]),members=new Set((item.centers||[]).flatMap(center=>center.member_global_indices||[]));svg.append(svgEl('rect',{x:x(mainStart),y:top,width:Math.max(1,x(mainEnd+1)-x(mainStart)),height:height-top-bottom,fill:'#14314a',opacity:.32}));for(const row of rows){let stroke='#8aa5bb';let sw=2;if(members.has(row.global_idx)){stroke='#68e8f9';sw=4}else if(roleConnector.has(row.global_idx)){stroke='#f59e0b';sw=4}else if(roleLeave.has(row.global_idx)){stroke='#c084fc';sw=4}else if(row.global_idx<mainStart||row.global_idx>mainEnd){stroke='#455e72';sw=1.3}svg.append(svgEl('line',{x1:x(row.global_idx),y1:y(row.p1),x2:x(row.global_idx+1),y2:y(row.p2),stroke,'stroke-width':sw,opacity:row.global_idx>=mainStart&&row.global_idx<=mainEnd?1:.58}))}for(const boundary of item.mechanical_boundaries||[]){const bx=x(boundary.endpoint_global_idx+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#60a5fa','stroke-width':1.2,'stroke-dasharray':'4 4'}))}for(const center of item.centers||[]){const cx1=x(center.start_seg_idx),cx2=x(center.end_seg_idx+1);svg.append(svgEl('line',{x1:cx1,y1:y(center.dd),x2:cx2,y2:y(center.dd),stroke:'#fbbf24','stroke-width':1.7,'stroke-dasharray':'6 3'}));svg.append(svgEl('line',{x1:cx1,y1:y(center.gg),x2:cx2,y2:y(center.gg),stroke:'#fbbf24','stroke-width':1.7,'stroke-dasharray':'6 3'}));svg.append(svgEl('text',{x:cx1+3,y:top+14+center.center_id*16,fill:'#e7f0f8','font-size':11,'font-family':'Times New Roman'},'C'+center.center_id+' DD '+Number(center.dd).toFixed(2)+' GG '+Number(center.gg).toFixed(2)))}const labelGroup=document.createElementNS(NS,'g');const mainRows=rows.filter(row=>row.global_idx>=mainStart&&row.global_idx<=mainEnd);if($('segIds').checked)for(const row of mainRows)labelGroup.append(svgEl('text',{x:x(row.global_idx+.5),y:height-18,fill:'#e5f1fb','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},row.global_idx));if($('prices').checked&&mainRows.length){const first=mainRows[0];labelGroup.append(svgEl('text',{x:x(first.global_idx),y:y(first.p1)-8,fill:'#ffe0a3','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(first.p1).toFixed(2)));for(const row of mainRows)labelGroup.append(svgEl('text',{x:x(row.global_idx+1),y:y(row.p2)+(row.p2>=row.p1?-8:16),fill:row.p2>=row.p1?'#baf8d3':'#ffc7cf','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(row.p2).toFixed(2)))}svg.append(labelGroup);updateLabelCount($('prices').checked&&mainRows.length?(mainRows.length+1):0,$('segIds').checked?mainRows.length:0)}
function addSummaryLine(parent,label,value,number=false){const line=document.createElement('div');const title=document.createElement('b');title.textContent=label+'：';line.append(title);const valueNode=document.createElement('span');if(number)valueNode.className='num';valueNode.textContent=String(value);line.append(valueNode);parent.append(line)}
function updateSummary(){const item=currentCase();if(!item)return;const box=$('summary');box.replaceChildren();addSummaryLine(box,'人工范围',item.main_range[0]+'–'+item.main_range[1]+'（'+(item.main_range[1]-item.main_range[0]+1)+' seg）',true);addSummaryLine(box,'原人工choice',item.original_choice===null?'未标注':(item.original_choice||'未知'));for(const center of item.centers||[])addSummaryLine(box,'center '+center.center_id,center.start_seg_idx+'–'+center.end_seg_idx+' / '+center.count+' seg / DD '+Number(center.dd).toFixed(2)+' GG '+Number(center.gg).toFixed(2),true);addSummaryLine(box,'connector',(item.connector_global_indices||[]).join(', ')||'无',true);addSummaryLine(box,'leave',(item.leave_global_indices||[]).join(', ')||'无',true);addSummaryLine(box,'机械边界',(item.mechanical_boundaries||[]).map(value=>value.endpoint_global_idx+' · '+(value.source_layer||'无source_layer')).join('；')||'无',true);const sourceLine=document.createElement('div');sourceLine.className='hint';sourceLine.textContent='annotation source hash '+data.source.html_sha256.slice(0,12)+'… · case manifest '+data.case_immutable_manifest_sha256.slice(0,12)+'…';box.append(sourceLine)}
function updateAnswers(){const item=currentCase();if(!item)return;const row=annotations.get(item.case_id);document.querySelectorAll('[data-choice-group]').forEach(group=>{const field=group.dataset.choiceGroup;group.querySelectorAll('button').forEach(button=>button.classList.toggle('active',button.dataset.value===row.answers[field]))});$('note').value=row.note||'';const complete=ANSWER_FIELDS.every(field=>row.answers[field]!==null);$('annotationStatus').textContent=item.case_id+' · '+(complete?'本例四项已完成':'本例尚未完成四项')}
function updateProgress(){const reviewed=[...annotations.values()].filter(row=>ANSWER_FIELDS.every(field=>row.answers[field]!==null)).length;$('progress').textContent='已完成 '+reviewed+'/'+cases.length;$('progress').classList.toggle('ok',reviewed===cases.length)}
function updateLabelCount(priceCount,segCount){$('priceLabelCount').textContent=$('prices').checked?'价格标签 '+priceCount:'价格标签已关闭';$('segLabelCount').textContent=$('segIds').checked?'序号标签 '+segCount:'序号标签已关闭'}
function render(){const item=currentCase();if(!item)return;$('casebar').textContent='第 '+(currentIndex+1)+'/'+cases.length+' 例 · '+item.case_id+' · 主范围 '+item.main_range[0]+'–'+item.main_range[1];draw();updateSummary();updateAnswers();updateProgress()}
function move(delta){currentIndex=(currentIndex+delta+cases.length)%cases.length;render()}
function fit(){const item=currentCase();if(!item)return;const usable=Math.max(120,$('viewport').clientWidth-90);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,item.context_range[1]-item.context_range[0]+1)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}
function exportReview(){try{const reviewDocument=makeDocument();validateReviewObject(reviewDocument);const blob=new Blob([JSON.stringify(reviewDocument,null,2)],{type:'application/json;charset=utf-8'});const url=URL.createObjectURL(blob);const anchor=document.createElement('a');anchor.href=url;anchor.download='xauusd_l0_center_independence_annotations.json';anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(error){showError('导出失败：'+safeText(error&&error.message))}}
async function importReview(file){try{const object=JSON.parse(await file.text());applyDocument(object);save();render()}catch(error){showError('导入失败：'+safeText(error&&error.message))}}
load();$('prevCase').addEventListener('click',()=>move(-1));$('nextCase').addEventListener('click',()=>move(1));$('caseJump').addEventListener('keydown',event=>{if(event.key==='Enter')$('jumpCase').click()});$('jumpCase').addEventListener('click',()=>{const query=$('caseJump').value.trim();const target=cases.find(item=>item.case_id===query||String(item.main_range[0])+'-'+String(item.main_range[1])===query);if(target){currentIndex=cases.findIndex(item=>item.case_id===target.case_id);render()}else showError('未找到该 case id 或范围')});$('zoom').addEventListener('input',event=>{zoomPx=event.target.valueAsNumber;draw()});$('zoomIn').addEventListener('click',()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()});$('zoomOut').addEventListener('click',()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()});$('fit').addEventListener('click',fit);for(const id of ['prices','segIds']){ $(id).addEventListener('input',draw);$(id).addEventListener('change',draw)}document.querySelectorAll('[data-choice-group] button').forEach(button=>button.addEventListener('click',()=>{const item=currentCase();const row=annotations.get(item.case_id);row.answers[button.parentElement.dataset.choiceGroup]=button.dataset.value;row.timestamp=new Date().toISOString();save();render()}));$('note').addEventListener('input',()=>{const item=currentCase();const row=annotations.get(item.case_id);row.note=$('note').value.slice(0,4000);row.timestamp=new Date().toISOString();save();updateAnswers()});$('exportReview').addEventListener('click',exportReview);$('importReview').addEventListener('change',event=>{const file=event.target.files&&event.target.files[0];if(file)importReview(file);event.target.value=''});const viewport=$('viewport');viewport.addEventListener('mousedown',event=>{dragging=true;moved=false;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')});window.addEventListener('mousemove',event=>{if(!dragging)return;const delta=event.clientX-dragX;if(Math.abs(delta)>3)moved=true;viewport.scrollLeft=scrollStart-delta});window.addEventListener('mouseup',()=>{dragging=false;viewport.classList.remove('dragging')});viewport.addEventListener('wheel',event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx;const mouse=event.clientX-viewport.getBoundingClientRect().left;const anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse});window.addEventListener('resize',()=>draw());render();
</script>
</body>
</html>
'''


def render_html(payload: Mapping[str, Any]) -> str:
    _validate_frozen_payload(payload)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    encoded = encoded.replace("</", "<\\/")
    return HTML_TEMPLATE.replace("__PAYLOAD__", encoded)


def _strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _derive_walk_ranges(
    scope: Iterable[int],
    boundary_after_segment_indices: Iterable[int],
) -> list[list[int]]:
    values = list(scope)
    if len(values) != 2 or not all(_strict_int(value) for value in values):
        raise ValueError("scope必须是两个整数")
    start, end = values
    boundaries = list(boundary_after_segment_indices)
    if boundaries != sorted(set(boundaries)):
        raise ValueError("边界切点必须有序且去重")
    if any(not _strict_int(value) or not start <= value < end for value in boundaries):
        raise ValueError("边界切点必须位于scope内部")
    output: list[list[int]] = []
    cursor = start
    for boundary in boundaries:
        output.append([cursor, boundary])
        cursor = boundary + 1
    output.append([cursor, end])
    return output


def _role_case_from_base(case: Mapping[str, Any]) -> dict[str, Any]:
    rows = [dict(row) for row in case.get("segments") or []]
    segment_ids = [int(row["global_idx"]) for row in rows]
    if len(segment_ids) != len(set(segment_ids)):
        raise ValueError("role sample segment索引重复")
    segment_id_set = set(segment_ids)
    role_by_index = {
        index: {"global_idx": index, "role": "unmarked", "center_id": None}
        for index in segment_ids
    }
    detector_centers = [dict(center) for center in case.get("centers") or []]
    manual_centers = []
    seen_center_ids: set[int] = set()
    for center in detector_centers:
        center_id = int(center["center_id"])
        if center_id in seen_center_ids:
            raise ValueError("detector center id重复")
        seen_center_ids.add(center_id)
        members = [int(value) for value in center.get("member_global_indices") or []]
        if any(value not in segment_id_set for value in members):
            raise ValueError("detector center成员超出样本context")
        for index in members:
            role_by_index[index] = {
                "global_idx": index,
                "role": "center_member",
                "center_id": center_id,
            }
        manual_centers.append(
            {
                "center_id": center_id,
                "member_global_indices": sorted(set(members)),
                "extension_global_indices": [],
            }
        )

    for role, key in (
        ("connector", "connector_global_indices"),
        ("leave", "leave_global_indices"),
    ):
        for value in case.get(key) or []:
            index = int(value)
            if index in role_by_index and role_by_index[index]["role"] == "unmarked":
                role_by_index[index] = {
                    "global_idx": index,
                    "role": role,
                    "center_id": None,
                }

    main_start, main_end = (int(value) for value in case["main_range"])
    boundaries = sorted(
        {
            int(value["endpoint_global_idx"])
            for value in case.get("mechanical_boundaries") or []
            if main_start <= int(value["endpoint_global_idx"]) < main_end
        }
    )
    default_annotation = {
        "case_id": str(case["case_id"]),
        "range": [main_start, main_end],
        "scope": [main_start, main_end],
        "segment_roles": [role_by_index[index] for index in sorted(segment_ids)],
        "manual_centers": manual_centers,
        "boundary_after_segment_indices": boundaries,
        "walk_ranges": _derive_walk_ranges([main_start, main_end], boundaries),
        "explanation": "",
        "confirmed": False,
        "timestamp": None,
    }
    return {
        "case_id": str(case["case_id"]),
        "main_range": [main_start, main_end],
        "context_range": [int(value) for value in case["context_range"]],
        "segments": rows,
        "detector_centers": detector_centers,
        "detector_connector_global_indices": [
            int(value) for value in case.get("connector_global_indices") or []
        ],
        "detector_leave_global_indices": [
            int(value) for value in case.get("leave_global_indices") or []
        ],
        "mechanical_boundaries": [
            dict(value) for value in case.get("mechanical_boundaries") or []
        ],
        "source_layers": [str(value) for value in case.get("source_layers") or []],
        "original_choice": case.get("original_choice"),
        "original_issues": [dict(value) for value in case.get("original_issues") or []],
        "default_annotation": default_annotation,
    }


def _role_annotation_keys() -> set[str]:
    return {
        "case_id",
        "range",
        "scope",
        "segment_roles",
        "manual_centers",
        "boundary_after_segment_indices",
        "walk_ranges",
        "explanation",
        "confirmed",
        "timestamp",
    }


def _validate_role_annotation(
    annotation: Mapping[str, Any],
    case: Mapping[str, Any],
) -> None:
    if set(annotation) != _role_annotation_keys():
        raise ValueError("role annotation字段不完整或包含未知字段")
    if annotation.get("case_id") != case.get("case_id"):
        raise ValueError("role annotation case_id不匹配")
    if annotation.get("range") != case.get("main_range"):
        raise ValueError("role annotation range不匹配")

    context = case.get("context_range")
    scope = annotation.get("scope")
    if (
        not isinstance(context, list)
        or len(context) != 2
        or not all(_strict_int(value) for value in context)
        or not isinstance(scope, list)
        or len(scope) != 2
        or not all(_strict_int(value) for value in scope)
        or scope[0] > scope[1]
        or scope[0] < context[0]
        or scope[1] > context[1]
    ):
        raise ValueError("scope必须是context内的有序整数范围")

    segments = case.get("segments")
    if not isinstance(segments, list):
        raise ValueError("case segments缺失")
    segment_ids = [int(row["global_idx"]) for row in segments]
    if len(segment_ids) != len(set(segment_ids)):
        raise ValueError("case segment索引重复")
    expected_ids = set(segment_ids)
    role_rows = annotation.get("segment_roles")
    if not isinstance(role_rows, list) or len(role_rows) != len(segment_ids):
        raise ValueError("segment_roles必须覆盖每个seg且不能重复")
    seen_indices: set[int] = set()
    role_by_index: dict[int, Mapping[str, Any]] = {}
    for row in role_rows:
        if not isinstance(row, Mapping) or set(row) != {"global_idx", "role", "center_id"}:
            raise ValueError("segment role字段不匹配")
        index = row.get("global_idx")
        if not _strict_int(index) or index not in expected_ids or index in seen_indices:
            raise ValueError("segment_roles索引必须完整且唯一")
        role = row.get("role")
        if role not in ROLE_VALUES:
            raise ValueError("segment role无效")
        seen_indices.add(index)
        role_by_index[index] = row
    if seen_indices != expected_ids:
        raise ValueError("segment_roles未覆盖完整L0 context")

    centers = annotation.get("manual_centers")
    if not isinstance(centers, list):
        raise ValueError("manual_centers必须是数组")
    center_ids: set[int] = set()
    center_views: dict[int, Mapping[str, Any]] = {}
    for center in centers:
        if not isinstance(center, Mapping) or set(center) != {
            "center_id",
            "member_global_indices",
            "extension_global_indices",
        }:
            raise ValueError("manual center字段不匹配")
        center_id = center.get("center_id")
        if not _strict_int(center_id) or center_id in center_ids:
            raise ValueError("manual center id必须整数且唯一")
        center_ids.add(center_id)
        center_views[center_id] = center
        for field in ("member_global_indices", "extension_global_indices"):
            values = center.get(field)
            if (
                not isinstance(values, list)
                or any(not _strict_int(value) or value not in expected_ids for value in values)
                or values != sorted(set(values))
            ):
                raise ValueError("manual center成员索引必须有序、去重且在context内")
        if set(center["member_global_indices"]) & set(center["extension_global_indices"]):
            raise ValueError("center member与extension不能重叠")

    for index, row in role_by_index.items():
        role = row["role"]
        center_id = row["center_id"]
        if role in ROLE_CENTER_VALUES:
            if not _strict_int(center_id) or center_id not in center_ids:
                raise ValueError("center角色必须绑定存在的manual center")
        elif center_id is not None:
            raise ValueError("非center角色不得绑定center")

    for center_id, center in center_views.items():
        expected_members = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_member" and row["center_id"] == center_id
        )
        expected_extensions = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_extension" and row["center_id"] == center_id
        )
        if center["member_global_indices"] != expected_members:
            raise ValueError("manual center member与segment role不一致")
        if center["extension_global_indices"] != expected_extensions:
            raise ValueError("manual center extension与segment role不一致")

    boundaries = annotation.get("boundary_after_segment_indices")
    if not isinstance(boundaries, list) or boundaries != sorted(set(boundaries)):
        raise ValueError("边界切点必须是有序去重数组")
    if any(not _strict_int(value) or not scope[0] <= value < scope[1] for value in boundaries):
        raise ValueError("边界切点必须位于scope内部")
    expected_walk_ranges = _derive_walk_ranges(scope, boundaries)
    if annotation.get("walk_ranges") != expected_walk_ranges:
        raise ValueError("walk_ranges必须由scope与边界切点一致派生")
    if not isinstance(annotation.get("explanation"), str) or len(annotation["explanation"]) > 4000:
        raise ValueError("说明文字无效")
    if not isinstance(annotation.get("confirmed"), bool):
        raise ValueError("confirmed必须是布尔值")
    timestamp = annotation.get("timestamp")
    if timestamp is not None and not isinstance(timestamp, str):
        raise ValueError("timestamp无效")


def _validate_role_payload(payload: Mapping[str, Any]) -> None:
    if payload.get("schema_version") != ROLE_PAYLOAD_SCHEMA:
        raise ValueError("role payload schema_version不匹配")
    if payload.get("export_schema_version") != ROLE_EXPORT_SCHEMA:
        raise ValueError("role payload export schema_version不匹配")
    if payload.get("domain") != list(DOMAIN):
        raise ValueError("role payload domain不匹配")
    source = payload.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("role payload source缺失")
    if source.get("review_sha256") != ANNOTATION_REVIEW_SHA256:
        raise ValueError("role payload review SHA未匹配冻结snapshot")
    if source.get("review_json") != REVIEW_PATH.relative_to(ROOT).as_posix():
        raise ValueError("role payload review source路径不匹配")
    if source.get("annotation_source_html") != ANNOTATION_SOURCE_HTML.relative_to(ROOT).as_posix():
        raise ValueError("role payload annotation source路径不匹配")
    if source.get("html_sha256") != _sha256(ANNOTATION_SOURCE_HTML):
        raise ValueError("role payload annotation HTML hash不匹配")
    manifest = _expected_manifest(payload)
    manifest_hash = payload.get("case_immutable_manifest_sha256")
    if manifest_hash != ANNOTATION_SAMPLE_MANIFEST_SHA256:
        raise ValueError("role payload manifest SHA未匹配冻结snapshot")
    if len(manifest) != len(SAMPLE_RANGES) or _manifest_hash(manifest) != manifest_hash:
        raise ValueError("role payload manifest无效")
    cases = payload.get("cases")
    if not isinstance(cases, list) or len(cases) != len(SAMPLE_RANGES):
        raise ValueError("role payload必须包含冻结的9例")
    case_ranges = {
        tuple(case.get("main_range") or [])
        for case in cases
        if isinstance(case, Mapping)
    }
    if case_ranges != set(SAMPLE_RANGES):
        raise ValueError("role payload样本范围不完整")
    seen_case_ids: set[str] = set()
    for case in cases:
        if not isinstance(case, Mapping):
            raise ValueError("role payload case无效")
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or case_id in seen_case_ids:
            raise ValueError("role payload case_id重复或缺失")
        seen_case_ids.add(case_id)
        default_annotation = case.get("default_annotation")
        if not isinstance(default_annotation, Mapping):
            raise ValueError("role payload default annotation缺失")
        if default_annotation.get("confirmed") is not False:
            raise ValueError("role payload默认confirmed必须为false")
        _validate_role_annotation(default_annotation, case)


def _build_role_payload() -> dict[str, Any]:
    base = _build_payload()
    role_cases = [_role_case_from_base(case) for case in base["cases"]]
    storage_material = (
        f"{base['storage_fingerprint']}:{ROLE_PAYLOAD_SCHEMA}:"
        f"{ANNOTATION_SAMPLE_MANIFEST_SHA256}"
    ).encode("utf-8")
    source = dict(base["source"])
    source["role_payload_schema_version"] = ROLE_PAYLOAD_SCHEMA
    payload = {
        "schema_version": ROLE_PAYLOAD_SCHEMA,
        "export_schema_version": ROLE_EXPORT_SCHEMA,
        "title": "XAUUSD L0 中枢独立性角色语义复核（9例）",
        "symbol": "XAUUSD",
        "base_level": "L0",
        "domain": list(DOMAIN),
        "context_radius": CONTEXT_RADIUS,
        "storage_fingerprint": hashlib.sha256(storage_material).hexdigest()[:24],
        "source": source,
        "case_immutable_manifest": [dict(item) for item in base["case_immutable_manifest"]],
        "case_immutable_manifest_sha256": base["case_immutable_manifest_sha256"],
        "rules": {
            "sample_role": "offline role questionnaire only; not production special cases",
            "segment_roles": sorted(ROLE_VALUES),
            "connector_leave": "connector/leave are annotations only and never enter DD/GG",
            "manual_centers": "editable semantic centers; detector centers remain read-only",
            "walk_ranges": "derived only from scope and ordered boundary cut points",
        },
        "progress": {
            "total_cases": len(role_cases),
            "reviewed_cases": 0,
            "unreviewed_cases": len(role_cases),
            "complete": False,
        },
        "cases": role_cases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    _validate_role_payload(payload)
    return payload


def _role_reviewed(annotation: Mapping[str, Any]) -> bool:
    scope_start, scope_end = annotation["scope"]
    return bool(annotation["confirmed"]) and all(
        row["role"] != "unmarked"
        for row in annotation["segment_roles"]
        if scope_start <= row["global_idx"] <= scope_end
    )


def _copy_role_annotation(annotation: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(annotation, ensure_ascii=False))


def make_role_annotation_document(
    payload: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    _validate_role_payload(payload)
    cases = payload["cases"]
    expected_by_id = {case["case_id"]: case for case in cases}
    supplied: dict[str, Mapping[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, Mapping):
            raise ValueError("role annotation row不是对象")
        case_id = row.get("case_id")
        if case_id not in expected_by_id or case_id in supplied:
            raise ValueError("role annotation包含未知或重复case")
        supplied[case_id] = row
    output_cases = []
    for case in cases:
        annotation = supplied.get(case["case_id"], case["default_annotation"])
        _validate_role_annotation(annotation, case)
        output_cases.append(_copy_role_annotation(annotation))
    reviewed = sum(_role_reviewed(annotation) for annotation in output_cases)
    return {
        "schema_version": ROLE_EXPORT_SCHEMA,
        "source": dict(payload["source"]),
        "case_immutable_manifest": [dict(item) for item in payload["case_immutable_manifest"]],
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


def validate_role_annotation_document(
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    _validate_role_payload(payload)
    if set(document) != {
        "schema_version",
        "source",
        "case_immutable_manifest",
        "case_immutable_manifest_sha256",
        "progress",
        "exported_at",
        "cases",
    }:
        raise ValueError("role export顶层字段不匹配")
    if document.get("schema_version") != ROLE_EXPORT_SCHEMA:
        raise ValueError("role export schema_version不匹配")
    if document.get("source") != payload["source"]:
        raise ValueError("role export source hash不匹配")
    if document.get("case_immutable_manifest") != payload["case_immutable_manifest"]:
        raise ValueError("role export immutable manifest被修改")
    if document.get("case_immutable_manifest_sha256") != ANNOTATION_SAMPLE_MANIFEST_SHA256:
        raise ValueError("role export manifest hash不匹配")
    if not isinstance(document.get("exported_at"), str):
        raise ValueError("role export exported_at无效")
    cases = document.get("cases")
    expected_cases = payload["cases"]
    if not isinstance(cases, list) or len(cases) != len(expected_cases):
        raise ValueError("role export必须完整包含9例")
    expected_by_id = {case["case_id"]: case for case in expected_cases}
    seen: set[str] = set()
    for annotation in cases:
        if not isinstance(annotation, Mapping):
            raise ValueError("role export case不是对象")
        case_id = annotation.get("case_id")
        if case_id in seen or case_id not in expected_by_id:
            raise ValueError("role export case集合不完整或重复")
        seen.add(case_id)
        _validate_role_annotation(annotation, expected_by_id[case_id])
    if seen != set(expected_by_id):
        raise ValueError("role export case集合不完整")
    progress = document.get("progress")
    reviewed = sum(_role_reviewed(annotation) for annotation in cases)
    if (
        not isinstance(progress, Mapping)
        or set(progress) != {"total_cases", "reviewed_cases", "unreviewed_cases", "complete"}
        or progress.get("total_cases") != len(cases)
        or progress.get("reviewed_cases") != reviewed
        or progress.get("unreviewed_cases") != len(cases) - reviewed
        or progress.get("complete") is not (reviewed == len(cases))
    ):
        raise ValueError("role export progress与case标注不一致")
    return dict(document)


GENERIC_STRUCTURE_JUDGEMENTS = frozenset(
    {
        "manual_partition_valid_after_role_correction",
        "manual_boundaries_need_adjustment",
        "production_conflict_confirmed",
        "uncertain",
    }
)


def _generic_role_reviewed(
    annotation: Mapping[str, Any],
    case: Mapping[str, Any] | None = None,
    *,
    exact_walk_count: int | None = None,
    exact_boundary_count: int | None = None,
    require_center_within_walks: bool = False,
) -> bool:
    if case is not None:
        try:
            _validate_generic_role_annotation(
                annotation,
                case,
                exact_walk_count=exact_walk_count,
                exact_boundary_count=exact_boundary_count,
                require_center_within_walks=require_center_within_walks,
            )
        except (TypeError, ValueError, KeyError):
            return False
    scope = annotation.get("scope") or []
    if (
        not isinstance(scope, list)
        or len(scope) != 2
        or not all(_strict_int(value) for value in scope)
    ):
        return False
    if annotation.get("confirmed") is not True:
        return False
    if "structure_judgement" in annotation and annotation.get("structure_judgement") not in GENERIC_STRUCTURE_JUDGEMENTS:
        return False
    return all(
        row.get("role") != "unmarked"
        for row in annotation.get("segment_roles") or []
        if scope[0] <= row.get("global_idx", -1) <= scope[1]
    )


def _validate_generic_role_annotation(
    annotation: Mapping[str, Any],
    case: Mapping[str, Any],
    *,
    exact_walk_count: int | None = None,
    exact_boundary_count: int | None = None,
    require_center_within_walks: bool = False,
) -> None:
    """Validate the common role contract used by the six-case tool.

    This validator is intentionally independent from the frozen nine-case
    schema.  It still enforces the same identity/role/center invariants and
    adds the structure judgement and odd-walk checks required by the role
    review plan.
    """
    default = case.get("default_annotation")
    if not isinstance(default, Mapping):
        raise ValueError("generic role case default annotation缺失")
    expected_keys = set(default)
    required_keys = {
        "case_id",
        "range",
        "scope",
        "segment_roles",
        "manual_centers",
        "boundary_after_segment_indices",
        "walk_ranges",
        "explanation",
        "confirmed",
        "timestamp",
    }
    if not required_keys.issubset(expected_keys) or set(annotation) != expected_keys:
        raise ValueError("generic role annotation字段不匹配")
    if annotation.get("case_id") != case.get("case_id"):
        raise ValueError("generic role annotation case_id不匹配")
    if annotation.get("range") != case.get("main_range"):
        raise ValueError("generic role annotation range不匹配")

    context = case.get("context_range")
    scope = annotation.get("scope")
    if (
        not isinstance(context, list)
        or len(context) != 2
        or not all(_strict_int(value) for value in context)
        or not isinstance(scope, list)
        or len(scope) != 2
        or not all(_strict_int(value) for value in scope)
        or scope[0] > scope[1]
        or scope[0] < context[0]
        or scope[1] > context[1]
    ):
        raise ValueError("generic role scope无效")

    segments = case.get("segments")
    if not isinstance(segments, list):
        raise ValueError("generic role case segments缺失")
    segment_ids = [int(row["global_idx"]) for row in segments]
    if len(segment_ids) != len(set(segment_ids)):
        raise ValueError("generic role case segment索引重复")
    expected_ids = set(segment_ids)

    role_rows = annotation.get("segment_roles")
    if not isinstance(role_rows, list) or len(role_rows) != len(segment_ids):
        raise ValueError("generic role segment_roles必须覆盖每个seg")
    role_by_index: dict[int, Mapping[str, Any]] = {}
    for row in role_rows:
        if not isinstance(row, Mapping) or set(row) != {
            "global_idx",
            "role",
            "center_id",
        }:
            raise ValueError("generic role segment字段不匹配")
        index = row.get("global_idx")
        if not _strict_int(index) or index not in expected_ids or index in role_by_index:
            raise ValueError("generic role segment索引不完整或重复")
        if row.get("role") not in ROLE_VALUES:
            raise ValueError("generic role segment role无效")
        role_by_index[index] = row
    if set(role_by_index) != expected_ids:
        raise ValueError("generic role segment_roles未覆盖完整context")

    centers = annotation.get("manual_centers")
    if not isinstance(centers, list):
        raise ValueError("generic role manual_centers无效")
    center_by_id: dict[int, Mapping[str, Any]] = {}
    for center in centers:
        if not isinstance(center, Mapping) or set(center) != {
            "center_id",
            "member_global_indices",
            "extension_global_indices",
        }:
            raise ValueError("generic role center字段不匹配")
        center_id = center.get("center_id")
        if not _strict_int(center_id) or center_id in center_by_id:
            raise ValueError("generic role center id无效")
        center_by_id[center_id] = center
        for field in ("member_global_indices", "extension_global_indices"):
            values = center.get(field)
            if (
                not isinstance(values, list)
                or any(not _strict_int(value) or value not in expected_ids for value in values)
                or values != sorted(set(values))
            ):
                raise ValueError("generic role center成员索引无效")
        if set(center["member_global_indices"]) & set(center["extension_global_indices"]):
            raise ValueError("generic role center member与extension重叠")

    for index, row in role_by_index.items():
        role = row["role"]
        center_id = row["center_id"]
        if role in ROLE_CENTER_VALUES:
            if not _strict_int(center_id) or center_id not in center_by_id:
                raise ValueError("generic role center角色未绑定center")
        elif center_id is not None:
            raise ValueError("generic role 非center不得绑定center")
    for center_id, center in center_by_id.items():
        members = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_member" and row["center_id"] == center_id
        )
        extensions = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_extension" and row["center_id"] == center_id
        )
        if center["member_global_indices"] != members:
            raise ValueError("generic role center member与segment role不一致")
        if center["extension_global_indices"] != extensions:
            raise ValueError("generic role center extension与segment role不一致")

    boundaries = annotation.get("boundary_after_segment_indices")
    if not isinstance(boundaries, list) or boundaries != sorted(set(boundaries)):
        raise ValueError("generic role boundary无效")
    if any(not _strict_int(value) or not scope[0] <= value < scope[1] for value in boundaries):
        raise ValueError("generic role boundary超出scope")
    expected_walk_ranges = _derive_walk_ranges(scope, boundaries)
    if annotation.get("walk_ranges") != expected_walk_ranges:
        raise ValueError("generic role walk_ranges必须由boundary派生")
    if exact_boundary_count is not None and len(boundaries) != exact_boundary_count:
        raise ValueError("generic role boundary数量不符合当前复核配置")
    if exact_walk_count is not None and len(expected_walk_ranges) != exact_walk_count:
        raise ValueError("generic role walk数量不符合当前复核配置")
    for walk_start, walk_end in expected_walk_ranges:
        if walk_start > walk_end or walk_end - walk_start + 1 < 3 or (walk_end - walk_start + 1) % 2 == 0:
            raise ValueError("generic role walk必须是连续奇数且不少于3段")

    # A manually defined center cannot silently span two editable walks.
    if require_center_within_walks:
        for center in centers:
            center_indices = sorted(
                set(center["member_global_indices"])
                | set(center["extension_global_indices"])
            )
            if center_indices and not any(
                walk_start <= center_indices[0]
                and center_indices[-1] <= walk_end
                for walk_start, walk_end in expected_walk_ranges
            ):
                raise ValueError("generic role center必须完整落在一个editable walk内")

    judgement = annotation.get("structure_judgement")
    if "structure_judgement" in expected_keys and judgement not in GENERIC_STRUCTURE_JUDGEMENTS:
        raise ValueError("generic role structure_judgement无效")
    if not isinstance(annotation.get("explanation"), str) or len(annotation["explanation"]) > 4000:
        raise ValueError("generic role explanation无效")
    if not isinstance(annotation.get("confirmed"), bool):
        raise ValueError("generic role confirmed必须是布尔值")
    if annotation.get("confirmed") and (
        not _generic_role_reviewed(annotation)
        or ("structure_judgement" in expected_keys and judgement not in GENERIC_STRUCTURE_JUDGEMENTS)
    ):
        raise ValueError("generic role confirmed必须完成角色与结构判断")
    timestamp = annotation.get("timestamp")
    if timestamp is not None and not isinstance(timestamp, str):
        raise ValueError("generic role timestamp无效")


def _validate_generic_role_payload(
    payload: Mapping[str, Any],
    *,
    exact_walk_count: int | None = None,
    exact_boundary_count: int | None = None,
    require_center_within_walks: bool = False,
) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError("generic role payload不是对象")
    for field in (
        "schema_version",
        "export_schema_version",
        "domain",
        "source",
        "case_immutable_manifest",
        "case_immutable_manifest_sha256",
        "cases",
    ):
        if field not in payload:
            raise ValueError(f"generic role payload缺少{field}")
    domain = payload.get("domain")
    if (
        not isinstance(domain, list)
        or len(domain) != 2
        or not all(_strict_int(value) for value in domain)
        or domain[0] > domain[1]
    ):
        raise ValueError("generic role payload domain无效")
    source = payload.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("generic role payload source无效")
    manifest = payload.get("case_immutable_manifest")
    if not isinstance(manifest, list):
        raise ValueError("generic role payload manifest无效")
    manifest_hash = payload.get("case_immutable_manifest_sha256")
    if not isinstance(manifest_hash, str) or _manifest_hash(manifest) != manifest_hash:
        raise ValueError("generic role payload manifest hash无效")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("generic role payload cases无效")
    manifest_by_id = {str(item.get("case_id")): item for item in manifest if isinstance(item, Mapping)}
    if len(manifest_by_id) != len(manifest) or set(manifest_by_id) != {str(case.get("case_id")) for case in cases}:
        raise ValueError("generic role payload case manifest集合不完整")
    seen: set[str] = set()
    for case in cases:
        if not isinstance(case, Mapping):
            raise ValueError("generic role payload case无效")
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or case_id in seen:
            raise ValueError("generic role payload case_id重复或缺失")
        seen.add(case_id)
        if manifest_by_id[case_id].get("range") != case.get("main_range"):
            raise ValueError("generic role payload case range与manifest不一致")
        annotation = case.get("default_annotation")
        if not isinstance(annotation, Mapping) or annotation.get("confirmed") is not False:
            raise ValueError("generic role payload默认annotation无效")
        _validate_generic_role_annotation(
            annotation,
            case,
            exact_walk_count=exact_walk_count,
            exact_boundary_count=exact_boundary_count,
            require_center_within_walks=require_center_within_walks,
        )


def make_role_annotation_document_generic(
    payload: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]] | None = None,
    *,
    exact_walk_count: int | None = None,
    exact_boundary_count: int | None = None,
    require_center_within_walks: bool = False,
) -> dict[str, Any]:
    """Build a strict export document for any payload using this role UI."""
    _validate_generic_role_payload(
        payload,
        exact_walk_count=exact_walk_count,
        exact_boundary_count=exact_boundary_count,
        require_center_within_walks=require_center_within_walks,
    )
    cases = payload["cases"]
    expected_by_id = {case["case_id"]: case for case in cases}
    supplied: dict[str, Mapping[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, Mapping):
            raise ValueError("generic role export case不是对象")
        case_id = row.get("case_id")
        if case_id not in expected_by_id or case_id in supplied:
            raise ValueError("generic role export case未知或重复")
        supplied[case_id] = row
    output_cases: list[dict[str, Any]] = []
    for case in cases:
        annotation = supplied.get(case["case_id"], case["default_annotation"])
        _validate_generic_role_annotation(
            annotation,
            case,
            exact_walk_count=exact_walk_count,
            exact_boundary_count=exact_boundary_count,
            require_center_within_walks=require_center_within_walks,
        )
        output_cases.append(_copy_role_annotation(annotation))
    reviewed = sum(
        _generic_role_reviewed(
            annotation,
            case,
            exact_walk_count=exact_walk_count,
            exact_boundary_count=exact_boundary_count,
            require_center_within_walks=require_center_within_walks,
        )
        for annotation, case in zip(output_cases, cases)
    )
    return {
        "schema_version": payload["export_schema_version"],
        "source": _copy_role_annotation(payload["source"]),
        "case_immutable_manifest": _copy_role_annotation(payload["case_immutable_manifest"]),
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


def validate_role_annotation_document_generic(
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    exact_walk_count: int | None = None,
    exact_boundary_count: int | None = None,
    require_center_within_walks: bool = False,
) -> dict[str, Any]:
    _validate_generic_role_payload(
        payload,
        exact_walk_count=exact_walk_count,
        exact_boundary_count=exact_boundary_count,
        require_center_within_walks=require_center_within_walks,
    )
    expected_keys = {
        "schema_version",
        "source",
        "case_immutable_manifest",
        "case_immutable_manifest_sha256",
        "progress",
        "exported_at",
        "cases",
    }
    if set(document) != expected_keys:
        raise ValueError("generic role export顶层字段不匹配")
    if document.get("schema_version") != payload.get("export_schema_version"):
        raise ValueError("generic role export schema不匹配")
    if document.get("source") != payload.get("source"):
        raise ValueError("generic role export source不匹配")
    if document.get("case_immutable_manifest") != payload.get("case_immutable_manifest"):
        raise ValueError("generic role export manifest内容不匹配")
    if document.get("case_immutable_manifest_sha256") != payload.get("case_immutable_manifest_sha256"):
        raise ValueError("generic role export manifest hash不匹配")
    if not isinstance(document.get("exported_at"), str):
        raise ValueError("generic role export exported_at无效")
    cases = document.get("cases")
    expected_cases = payload["cases"]
    if not isinstance(cases, list) or len(cases) != len(expected_cases):
        raise ValueError("generic role export case数量不匹配")
    expected_by_id = {case["case_id"]: case for case in expected_cases}
    seen: set[str] = set()
    for annotation in cases:
        if not isinstance(annotation, Mapping):
            raise ValueError("generic role export annotation无效")
        case_id = annotation.get("case_id")
        if case_id in seen or case_id not in expected_by_id:
            raise ValueError("generic role export case集合不完整")
        seen.add(case_id)
        _validate_generic_role_annotation(
            annotation,
            expected_by_id[case_id],
            exact_walk_count=exact_walk_count,
            exact_boundary_count=exact_boundary_count,
            require_center_within_walks=require_center_within_walks,
        )
    if seen != set(expected_by_id):
        raise ValueError("generic role export case集合不完整")
    progress = document.get("progress")
    reviewed = sum(
        _generic_role_reviewed(
            annotation,
            expected_by_id[annotation["case_id"]],
            exact_walk_count=exact_walk_count,
            exact_boundary_count=exact_boundary_count,
            require_center_within_walks=require_center_within_walks,
        )
        for annotation in cases
    )
    if (
        not isinstance(progress, Mapping)
        or set(progress) != {"total_cases", "reviewed_cases", "unreviewed_cases", "complete"}
        or progress.get("total_cases") != len(cases)
        or progress.get("reviewed_cases") != reviewed
        or progress.get("unreviewed_cases") != len(cases) - reviewed
        or progress.get("complete") is not (reviewed == len(cases))
    ):
        raise ValueError("generic role export progress无效")
    return dict(document)


ROLE_HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__ROLE_TITLE__</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#2a4861;--text:#e7f0f8;--muted:#9db2c4;--manual:#fbbf24;--member:#68e8f9;--extension:#34d399;--connector:#f59e0b;--leave:#c084fc;--other:#8aa5bb;--uncertain:#fb7185;--unmarked:#526b7e;--algo:#60a5fa;--ok:#67e8a4;--bad:#ff8d9c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:"Times New Roman",KaiTi,"楷体",serif}button,input,select,textarea{font:14px "Times New Roman",KaiTi,"楷体",serif;background:#102438;color:var(--text);border:1px solid #365a76;border-radius:7px;padding:6px 8px}button{cursor:pointer}button:hover{border-color:#9bc7e8}header{position:sticky;top:0;z-index:10;background:#081522f2;border-bottom:1px solid var(--line);padding:10px 14px}h1{font-size:20px;margin:0 0 8px}.toolbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.toolbar label{white-space:nowrap}.grow{flex:1}.saved{color:var(--muted);font-size:12px}.primary{border-color:var(--manual);color:var(--manual)}main{padding:12px 14px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;margin-bottom:10px}.casebar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.num,.numeric,svg text{font-family:"Times New Roman",serif}.hint,.legend{font-size:12px;color:var(--muted);line-height:1.55;margin-top:7px}.legend{display:flex;gap:14px;flex-wrap:wrap}.sw{display:inline-block;width:18px;height:4px;vertical-align:3px;margin-right:4px}#viewport{width:100%;height:min(62vh,650px);min-height:400px;overflow-x:auto;overflow-y:hidden;background:#06131f;border-radius:8px;cursor:grab}#viewport.dragging{cursor:grabbing}#chart{display:block;height:100%;min-height:400px}.bottom{display:grid;grid-template-columns:minmax(300px,430px) 1fr;gap:10px}.summary{line-height:1.62}.summary b{color:#dceeff}.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}.field{display:flex;align-items:center;gap:6px}.field input{min-width:0;width:100%}.rolebar,.boundarybar,.centerbar{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.rolebar button.active{border-color:var(--manual);color:var(--manual);box-shadow:0 0 0 1px var(--manual) inset}.rolebar button{padding:6px 9px}.roles-list,.center-list,.boundary-list{display:flex;gap:5px;flex-wrap:wrap;margin-top:7px}.tag{border:1px solid #28455d;border-radius:6px;padding:4px 6px;font-size:12px}.tag button{padding:1px 5px;margin-left:4px}.status-ok{color:var(--ok)}.status-bad{color:var(--bad)}textarea{width:100%;min-height:68px;resize:vertical}.answer-note{display:grid;gap:8px}.compact{font-size:12px}.danger{border-color:var(--bad);color:var(--bad)}#selectionInfo,#roleCounts{font-size:12px;color:var(--muted);line-height:1.5}@media(max-width:980px){.bottom{grid-template-columns:1fr}.grid{grid-template-columns:1fr}#viewport{height:56vh}}
</style>
</head>
<body>
<header>
  <h1>__ROLE_HEADING__</h1>
  <div class="toolbar">
    <button id="prevCase">上一例</button><button id="nextCase">下一例</button>
    <label>跳转 <input id="caseJump" size="16" placeholder="case id / 范围"></label><button id="jumpCase">跳转</button>
    <label>缩放 <input id="zoom" type="range" min="8" max="90" value="28" step="1"></label><button id="zoomOut">缩小</button><button id="zoomIn">放大</button><button id="fit">适合窗口</button>
    <label><input id="prices" type="checkbox" checked> 显示端点价格</label><label><input id="segIds" type="checkbox" checked> 显示 seg 序号</label>
    <span class="grow"></span><span id="priceLabelCount" class="numeric">价格标签 0</span><span id="segLabelCount" class="numeric">序号标签 0</span><span id="progress" class="numeric">已完成 0/__ROLE_PROGRESS_CASE_COUNT__</span><span id="saved" class="saved"></span>
    <button id="exportRole" class="primary">导出角色标注</button><label>导入结果<input id="importRole" type="file" accept="application/json" hidden></label>
  </div>
</header>
<main>
  <section class="panel">
    <div id="casebar" class="casebar"></div>
    <div id="viewport"><svg id="chart" aria-label="L0 中枢独立性角色标注走势图"></svg></div>
    <div class="hint">点击 seg 选择，Shift+点击可多选；角色只写入人工标注，不参与生产 DD/GG 或并入判断。原 detector center、机械边界、connector/leave 均为只读参考。</div>
    <div class="legend"><span><i class="sw" style="background:#68e8f9"></i>center_member</span><span><i class="sw" style="background:#34d399"></i>center_extension</span><span><i class="sw" style="background:#f59e0b"></i>connector（不纳入DD/GG）</span><span><i class="sw" style="background:#c084fc"></i>leave（不纳入DD/GG）</span><span><i class="sw" style="background:#8aa5bb"></i>other</span><span><i class="sw" style="background:#fb7185"></i>uncertain</span><span><i class="sw" style="background:#60a5fa"></i>机械边界</span></div>
  </section>
  <section class="panel">
    <div class="rolebar">
      <span>将选中 seg 标为：</span><button data-role="center_member">center_member</button><button data-role="center_extension">center_extension</button><button data-role="connector">connector</button><button data-role="leave">leave</button><button data-role="other">other</button><button data-role="uncertain">uncertain</button><button data-role="unmarked">未标</button>
      <label>绑定人工 center <select id="centerSelect"></select></label><button id="addCenter">新增 center</button><button id="deleteCenter" class="danger">删除选中 center</button>
    </div>
    <div id="centerList" class="center-list"></div>
    <div id="selectionInfo"></div><div id="roleCounts"></div><button id="confirmCase" class="primary">确认本例</button><span id="confirmationStatus" class="hint"></span>__ROLE_STRUCTURE_JUDGEMENT_CONTROL__
    <div class="hint">center_member / center_extension 必须绑定人工 center；删除 center 会把该 center 的 seg 退回“未标”。connector 和 leave 保持独立角色，不用于计算 DD/GG。</div>
  </section>
  <section class="bottom">
    <div class="panel summary" id="summary"></div>
    <div class="panel">
      <div class="grid">
        <label class="field">scope起点 <input id="scopeStart" inputmode="numeric"></label><label class="field">scope终点 <input id="scopeEnd" inputmode="numeric"></label>
      </div>
      <div class="hint">scope 是本例可编辑的完整 L0 范围，必须落在显示 context 内；默认使用样本主范围。范围外 seg 保留显示但不计入完成度。</div>
      <div class="boundarybar"><label>边界切点（after seg） <input id="boundaryInput" inputmode="numeric" size="10"></label><button id="addBoundary">添加边界</button></div>
      <div id="boundaryList" class="boundary-list"></div><div id="walkRanges" class="hint"></div>
      <div class="answer-note"><label>解释说明<textarea id="explanation" maxlength="4000" placeholder="说明人工 center 独立性、角色判断、边界及走势范围依据"></textarea></label></div>
      <div id="annotationStatus" class="hint"></div>
    </div>
  </section>
</main>
<!-- ROLE_REVIEW_DATA_NOT_USED_AS_PRODUCTION_INPUT -->
<script id="role-data" type="application/json">__ROLE_PAYLOAD__</script>
<script>
const data=JSON.parse(document.getElementById('role-data').textContent);
 const FROZEN_REVIEW_SHA='__ROLE_REVIEW_SHA__';const FROZEN_MANIFEST_SHA='__ROLE_MANIFEST_SHA__';const PAYLOAD_SCHEMA='__ROLE_PAYLOAD_SCHEMA__';const EXPORT_SCHEMA='__ROLE_EXPORT_SCHEMA__';const ROLE_VALUES=new Set(__ROLE_VALUES__);const CENTER_ROLES=new Set(__ROLE_CENTER_VALUES__);const REQUIRE_STRUCTURE_JUDGEMENT=__ROLE_REQUIRE_STRUCTURE_JUDGEMENT__;const STRUCTURE_JUDGEMENTS=new Set(__ROLE_STRUCTURE_JUDGEMENTS__);const REQUIRE_VALID_WALKS=__ROLE_REQUIRE_VALID_WALKS__;const EXACT_WALK_COUNT=__ROLE_EXACT_WALK_COUNT__;const EXACT_BOUNDARY_COUNT=__ROLE_EXACT_BOUNDARY_COUNT__;const REQUIRE_CENTER_WITHIN_WALKS=__ROLE_REQUIRE_CENTER_WITHIN_WALKS__;const FULL_CONFIRMATION_VALIDATION=__ROLE_FULL_CONFIRMATION_VALIDATION__;const cases=data.cases||[];const caseById=new Map(cases.map(item=>[item.case_id,item]));const storageKey='__ROLE_STORAGE_NAMESPACE__'+data.storage_fingerprint;let currentIndex=0;let zoomPx=28;let dragging=false;let dragX=0;let scrollStart=0;let selected=new Set();
function $(id){return document.getElementById(id)}function isRecord(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)}function strictInteger(value){return typeof value==='number'&&Number.isSafeInteger(value)}function safeText(value){return typeof value==='string'?value:''}function clone(value){return JSON.parse(JSON.stringify(value))}function same(a,b){if(a===b)return true;if(typeof a!==typeof b||a===null||b===null)return false;if(Array.isArray(a))return Array.isArray(b)&&a.length===b.length&&a.every((value,index)=>same(value,b[index]));if(isRecord(a)&&isRecord(b)){const ak=Object.keys(a).sort(),bk=Object.keys(b).sort();return same(ak,bk)&&ak.every(key=>same(a[key],b[key]))}return false}function exactKeys(object,keys){return isRecord(object)&&same(Object.keys(object).sort(),keys.slice().sort())}function expectedIds(item){return item.segments.map(row=>row.global_idx)}function sortedUnique(values){return values.slice().sort((a,b)=>a-b).filter((value,index,array)=>index===0||value!==array[index-1])}function deriveWalkRanges(scope,boundaries){const out=[];let cursor=scope[0];for(const cut of boundaries){out.push([cursor,cut]);cursor=cut+1}out.push([cursor,scope[1]]);return out}
function validateRoleCase(annotation,item){if(!exactKeys(annotation,['case_id','range','scope','segment_roles','manual_centers','boundary_after_segment_indices','walk_ranges','explanation','timestamp']))throw new Error('role case字段不完整');if(annotation.case_id!==item.case_id||!same(annotation.range,item.main_range))throw new Error('role case身份或range不匹配');const context=item.context_range,scope=annotation.scope;if(!Array.isArray(scope)||scope.length!==2||!strictInteger(scope[0])||!strictInteger(scope[1])||scope[0]>scope[1]||scope[0]<context[0]||scope[1]>context[1])throw new Error('scope无效');const ids=expectedIds(item),idSet=new Set(ids),rows=annotation.segment_roles;if(!Array.isArray(rows)||rows.length!==ids.length)throw new Error('segment_roles必须覆盖每个seg');const roleMap=new Map();for(const row of rows){if(!exactKeys(row,['global_idx','role','center_id'])||!strictInteger(row.global_idx)||!idSet.has(row.global_idx)||roleMap.has(row.global_idx)||!ROLE_VALUES.has(row.role))throw new Error('segment role索引或值无效');roleMap.set(row.global_idx,row)}if(roleMap.size!==idSet.size)throw new Error('segment role索引不完整');const centers=annotation.manual_centers;if(!Array.isArray(centers))throw new Error('manual centers无效');const centerMap=new Map();for(const center of centers){if(!exactKeys(center,['center_id','member_global_indices','extension_global_indices'])||!strictInteger(center.center_id)||centerMap.has(center.center_id))throw new Error('manual center id无效');for(const field of ['member_global_indices','extension_global_indices']){if(!Array.isArray(center[field])||center[field].some(value=>!strictInteger(value)||!idSet.has(value))||!same(center[field],sortedUnique(center[field])))throw new Error('manual center成员无效')}if(center.member_global_indices.some(value=>center.extension_global_indices.includes(value)))throw new Error('center member/extension重叠');centerMap.set(center.center_id,center)}for(const row of rows){if(CENTER_ROLES.has(row.role)){if(!strictInteger(row.center_id)||!centerMap.has(row.center_id))throw new Error('center role未绑定manual center')}else if(row.center_id!==null)throw new Error('非center role不能绑定center')}for(const [centerId,center] of centerMap){const members=sortedUnique(rows.filter(row=>row.role==='center_member'&&row.center_id===centerId).map(row=>row.global_idx));const extensions=sortedUnique(rows.filter(row=>row.role==='center_extension'&&row.center_id===centerId).map(row=>row.global_idx));if(!same(center.member_global_indices,members)||!same(center.extension_global_indices,extensions))throw new Error('manual center与segment role不一致')}const boundaries=annotation.boundary_after_segment_indices;if(!Array.isArray(boundaries)||!same(boundaries,sortedUnique(boundaries))||boundaries.some(value=>!strictInteger(value)||value<scope[0]||value>=scope[1]))throw new Error('边界切点无效');if(!same(annotation.walk_ranges,deriveWalkRanges(scope,boundaries)))throw new Error('walk_ranges必须由边界派生');if(typeof annotation.explanation!=='string'||annotation.explanation.length>4000)throw new Error('解释说明无效');if(annotation.timestamp!==null&&typeof annotation.timestamp!=='string')throw new Error('timestamp无效')}
function validateConfirmedCase(annotation,item){if(!isRecord(annotation)||typeof annotation.confirmed!=='boolean')throw new Error('confirmed必须是布尔值');const legacy=clone(annotation);delete legacy.confirmed;validateRoleCase(legacy,item)}function validatePayload(){if(data.schema_version!==PAYLOAD_SCHEMA||data.export_schema_version!==EXPORT_SCHEMA||!same(data.domain,[4229,5717])||data.source.review_sha256!==FROZEN_REVIEW_SHA||data.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!Array.isArray(data.cases)||data.cases.length!==9)throw new Error('冻结role payload无效');const ranges=new Set();for(const item of data.cases){if(!isRecord(item)||ranges.has(String(item.main_range))){throw new Error('role sample case重复')}ranges.add(String(item.main_range));validateConfirmedCase(item.default_annotation,item)}if(ranges.size!==9)throw new Error('role sample case不完整')}
validatePayload();let states=new Map(cases.map(item=>[item.case_id,clone(item.default_annotation)]));
function currentCase(){return cases[currentIndex]||null}function currentState(){const item=currentCase();return item?states.get(item.case_id):null}function scopeComplete(annotation){return annotation.segment_roles.filter(row=>annotation.scope[0]<=row.global_idx&&row.global_idx<=annotation.scope[1]).every(row=>row.role!=='unmarked')}function reviewed(annotation){return annotation.confirmed===true&&scopeComplete(annotation)}function makeDocument(){const outputCases=cases.map(item=>clone(states.get(item.case_id)));const reviewedCases=outputCases.filter(reviewed).length;return {schema_version:EXPORT_SCHEMA,source:clone(data.source),case_immutable_manifest:clone(data.case_immutable_manifest),case_immutable_manifest_sha256:data.case_immutable_manifest_sha256,progress:{total_cases:outputCases.length,reviewed_cases:reviewedCases,unreviewed_cases:outputCases.length-reviewedCases,complete:reviewedCases===outputCases.length},exported_at:new Date().toISOString(),cases:outputCases}}
function validateDocument(object){if(!exactKeys(object,['schema_version','source','case_immutable_manifest','case_immutable_manifest_sha256','progress','exported_at','cases'])||object.schema_version!==EXPORT_SCHEMA||!same(object.source,data.source)||object.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!same(object.case_immutable_manifest,data.case_immutable_manifest)||typeof object.exported_at!=='string'||!Array.isArray(object.cases)||object.cases.length!==cases.length)throw new Error('导入JSON顶层或冻结源无效');const seen=new Set();for(const annotation of object.cases){if(!isRecord(annotation)||seen.has(annotation.case_id)||!caseById.has(annotation.case_id))throw new Error('导入case集合不完整');seen.add(annotation.case_id);validateConfirmedCase(annotation,caseById.get(annotation.case_id))}if(seen.size!==cases.length)throw new Error('导入case集合不完整');const progress=object.progress,done=object.cases.filter(reviewed).length;if(!isRecord(progress)||!exactKeys(progress,['total_cases','reviewed_cases','unreviewed_cases','complete'])||progress.total_cases!==cases.length||progress.reviewed_cases!==done||progress.unreviewed_cases!==cases.length-done||progress.complete!==(done===cases.length))throw new Error('导入progress无效');return object}
function showError(message){$('annotationStatus').textContent=message;$('saved').textContent='结果已拒绝';$('annotationStatus').className='hint status-bad'}function touch(annotation){annotation.confirmed=false;annotation.timestamp=new Date().toISOString()}function syncCenters(annotation){for(const center of annotation.manual_centers){center.member_global_indices=sortedUnique(annotation.segment_roles.filter(row=>row.role==='center_member'&&row.center_id===center.center_id).map(row=>row.global_idx));center.extension_global_indices=sortedUnique(annotation.segment_roles.filter(row=>row.role==='center_extension'&&row.center_id===center.center_id).map(row=>row.global_idx))}annotation.walk_ranges=deriveWalkRanges(annotation.scope,annotation.boundary_after_segment_indices)}function replaceState(document){validateDocument(document);const next=new Map(document.cases.map(annotation=>[annotation.case_id,clone(annotation)]));localStorage.setItem(storageKey,JSON.stringify(document));states=next;render()}
function save(){try{const document=makeDocument();validateDocument(document);localStorage.setItem(storageKey,JSON.stringify(document));$('saved').textContent='已保存 '+new Date().toLocaleTimeString();$('annotationStatus').className='hint status-ok';updateProgress();return true}catch(error){showError('保存失败：'+safeText(error&&error.message));return false}}function load(){try{const raw=localStorage.getItem(storageKey);if(raw){const object=JSON.parse(raw);validateDocument(object);states=new Map(object.cases.map(annotation=>[annotation.case_id,clone(annotation)]))}}catch(error){showError('本地标注已拒绝：'+safeText(error&&error.message))}}
function svgEl(name,attrs,text){const node=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [key,value] of Object.entries(attrs||{}))node.setAttribute(key,String(value));if(text!==undefined)node.textContent=String(text);return node}function roleOf(annotation,index){return annotation.segment_roles.find(row=>row.global_idx===index)||{role:'unmarked',center_id:null}}function roleColor(role){return ({center_member:'#68e8f9',center_extension:'#34d399',connector:'#f59e0b',leave:'#c084fc',other:'#8aa5bb',uncertain:'#fb7185',unmarked:'#526b7e'})[role]||'#8aa5bb'}
function draw(){const item=currentCase(),annotation=currentState();if(!item||!annotation)return;const viewport=$('viewport'),svg=$('chart'),rows=item.segments,start=item.context_range[0],end=item.context_range[1],x0=60,width=Math.max(viewport.clientWidth-12,Math.round((end-start+1)*zoomPx+140)),height=Math.max(400,viewport.clientHeight||520),prices=rows.flatMap(row=>[row.p1,row.p2,row.low,row.high]).filter(value=>typeof value==='number'&&Number.isFinite(value));let lo=Math.min(...prices),hi=Math.max(...prices);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;const top=34,bottom=72,x=index=>x0+(index-start)*zoomPx,y=price=>top+(hi-price)/(hi-lo)*(height-top-bottom);svg.setAttribute('width',width);svg.setAttribute('height',height);svg.style.width=width+'px';svg.style.height=height+'px';svg.replaceChildren();svg.append(svgEl('rect',{x:x(annotation.scope[0]),y:top,width:Math.max(1,x(annotation.scope[1]+1)-x(annotation.scope[0])),height:height-top-bottom,fill:'#14314a',opacity:.32}));for(const row of rows){const role=roleOf(annotation,row.global_idx),selectedHere=selected.has(row.global_idx);const line=svgEl('line',{x1:x(row.global_idx),y1:y(row.p1),x2:x(row.global_idx+1),y2:y(row.p2),stroke:roleColor(role.role),'stroke-width':selectedHere?6:(role.role==='unmarked'?2.2:4),opacity:row.global_idx>=annotation.scope[0]&&row.global_idx<=annotation.scope[1]?1:.55});line.dataset.segIndex=String(row.global_idx);line.addEventListener('click',event=>{if(event.shiftKey){if(selected.has(row.global_idx))selected.delete(row.global_idx);else selected.add(row.global_idx)}else{selected=new Set([row.global_idx])}updateSelection();draw()});svg.append(line)}for(const boundary of item.mechanical_boundaries||[]){const bx=x(boundary.endpoint_global_idx+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#60a5fa','stroke-width':1.2,'stroke-dasharray':'4 4'}))}for(const cut of annotation.boundary_after_segment_indices){const bx=x(cut+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#67e8a4','stroke-width':2,'stroke-dasharray':'7 3'}))}for(const center of item.detector_centers||[]){const cx1=x(center.start_seg_idx),cx2=x(center.end_seg_idx+1);svg.append(svgEl('line',{x1:cx1,y1:y(center.dd),x2:cx2,y2:y(center.dd),stroke:'#fbbf24','stroke-width':1.7,'stroke-dasharray':'6 3'}));svg.append(svgEl('line',{x1:cx1,y1:y(center.gg),x2:cx2,y2:y(center.gg),stroke:'#fbbf24','stroke-width':1.7,'stroke-dasharray':'6 3'}));svg.append(svgEl('text',{x:cx1+3,y:top+14+Number(center.center_id)*16,fill:'#e7f0f8','font-size':11,'font-family':'Times New Roman'},'detector C'+center.center_id+' DD '+Number(center.dd).toFixed(2)+' GG '+Number(center.gg).toFixed(2)))}const labels=document.createElementNS('http://www.w3.org/2000/svg','g');const labelRows=rows;if($('segIds').checked)for(const row of labelRows)labels.append(svgEl('text',{x:x(row.global_idx+.5),y:height-19,fill:'#e5f1fb','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},row.global_idx));if($('prices').checked&&labelRows.length){const first=labelRows[0];labels.append(svgEl('text',{x:x(first.global_idx),y:y(first.p1)-8,fill:'#ffe0a3','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(first.p1).toFixed(2)));for(const row of labelRows)labels.append(svgEl('text',{x:x(row.global_idx+1),y:y(row.p2)+(row.p2>=row.p1?-8:16),fill:row.p2>=row.p1?'#baf8d3':'#ffc7cf','font-size':zoomPx>=20?11:9,'font-family':'Times New Roman','text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(row.p2).toFixed(2)))}svg.append(labels);$('priceLabelCount').textContent=$('prices').checked?'价格标签 '+(labelRows.length+1):'价格标签已关闭';$('segLabelCount').textContent=$('segIds').checked?'序号标签 '+labelRows.length:'序号标签已关闭'}
function addLine(parent,label,value){const line=document.createElement('div'),title=document.createElement('b'),text=document.createElement('span');title.textContent=label+'：';text.textContent=String(value);line.append(title,text);parent.append(line)}function updateSummary(){const item=currentCase(),annotation=currentState();if(!item||!annotation)return;const box=$('summary');box.replaceChildren();addLine(box,'样本范围',item.main_range[0]+'–'+item.main_range[1]);addLine(box,'可编辑context',item.context_range[0]+'–'+item.context_range[1]);addLine(box,'原人工choice',item.original_choice===null?'未标注':(item.original_choice||'未知'));addLine(box,'scope',annotation.scope[0]+'–'+annotation.scope[1]);addLine(box,'derived walk ranges',annotation.walk_ranges.map(value=>value[0]+'–'+value[1]).join('，'));for(const center of item.detector_centers||[])addLine(box,'只读 detector C'+center.center_id,center.start_seg_idx+'–'+center.end_seg_idx+' / '+center.count+' seg / DD '+Number(center.dd).toFixed(2)+' GG '+Number(center.gg).toFixed(2));addLine(box,'只读 detector connector',(item.detector_connector_global_indices||[]).join(', ')||'无');addLine(box,'只读 detector leave',(item.detector_leave_global_indices||[]).join(', ')||'无');addLine(box,'机械边界',(item.mechanical_boundaries||[]).map(value=>value.endpoint_global_idx+' · '+(value.source_layer||'无source_layer')).join('；')||'无');const hint=document.createElement('div');hint.className='hint';hint.textContent='source '+data.source.html_sha256.slice(0,12)+'… · immutable manifest '+data.case_immutable_manifest_sha256.slice(0,12)+'…';box.append(hint)}function updateSelection(){const values=Array.from(selected).sort((a,b)=>a-b);$('selectionInfo').textContent=values.length?'已选择 '+values.length+' 个 seg：'+values.join(', '):'尚未选择 seg；点击线段选择，Shift+点击可多选'}function updateRoleCounts(){const annotation=currentState(),counts={center_member:0,center_extension:0,connector:0,leave:0,other:0,uncertain:0,unmarked:0};for(const row of annotation.segment_roles)counts[row.role]+=1;$('roleCounts').textContent='角色计数：'+Object.entries(counts).map(entry=>entry[0]+' '+entry[1]).join(' · ')}
function renderCenters(){const annotation=currentState(),select=$('centerSelect'),list=$('centerList'),previousCenter=select.value;select.replaceChildren();const empty=document.createElement('option');empty.value='';empty.textContent='请选择人工 center';select.append(empty);for(const center of annotation.manual_centers){const option=document.createElement('option');option.value=String(center.center_id);option.textContent='C'+center.center_id+'（成员 '+center.member_global_indices.length+' / 延伸 '+center.extension_global_indices.length+'）';select.append(option)}list.replaceChildren();for(const center of annotation.manual_centers){const tag=document.createElement('span');tag.className='tag';tag.textContent='C'+center.center_id+' member['+center.member_global_indices.join(',')+'] extension['+center.extension_global_indices.join(',')+']';list.append(tag)}if(annotation.manual_centers.some(center=>String(center.center_id)===previousCenter))select.value=previousCenter}function renderBoundaries(){const annotation=currentState();$('scopeStart').value=String(annotation.scope[0]);$('scopeEnd').value=String(annotation.scope[1]);const list=$('boundaryList');list.replaceChildren();for(const cut of annotation.boundary_after_segment_indices){const tag=document.createElement('span');tag.className='tag';tag.textContent='after '+cut;const remove=document.createElement('button');remove.type='button';remove.textContent='删除';remove.addEventListener('click',()=>{annotation.boundary_after_segment_indices=annotation.boundary_after_segment_indices.filter(value=>value!==cut);touch(annotation);save();render()});tag.append(remove);list.append(tag)}$('walkRanges').textContent='derived walk ranges：'+annotation.walk_ranges.map(value=>value[0]+'–'+value[1]).join('，')}function render(){const item=currentCase();if(!item)return;$('casebar').textContent='第 '+(currentIndex+1)+'/'+cases.length+' 例 · '+item.case_id+' · 主范围 '+item.main_range[0]+'–'+item.main_range[1];draw();updateSummary();renderCenters();renderBoundaries();updateSelection();updateRoleCounts();updateProgress();const annotation=currentState();$('explanation').value=annotation.explanation||'';$('annotationStatus').textContent=item.case_id+' · '+(reviewed(annotation)?'本例已确认并计入进度':annotation.confirmed?'已确认但scope内仍有未标 seg':'scope内角色已填写后还需点击“确认本例”');$('confirmCase').textContent=annotation.confirmed?'取消确认本例':'确认本例';$('confirmCase').classList.toggle('active',annotation.confirmed);$('confirmationStatus').textContent=annotation.confirmed?'当前已确认；任何编辑都会自动取消确认':'当前未确认，导出后不计入完成度';$('annotationStatus').className='hint '+(reviewed(annotation)?'status-ok':'')}
function updateProgress(){const done=Array.from(states.values()).filter(reviewed).length;$('progress').textContent='已完成 '+done+'/'+cases.length;$('progress').classList.toggle('status-ok',done===cases.length)}function confirmCurrent(){const annotation=currentState();if(annotation.confirmed){annotation.confirmed=false;annotation.timestamp=new Date().toISOString();save();render();return}if(!scopeComplete(annotation)){showError('scope内仍有未标 seg，完成角色标注后才能确认');return}annotation.confirmed=true;annotation.timestamp=new Date().toISOString();save();render()}function move(delta){currentIndex=(currentIndex+delta+cases.length)%cases.length;selected=new Set();render()}function parseIntegerText(value){return /^-?\d+$/.test(value.trim())?Number.parseInt(value.trim(),10):null}function applyRole(role){const annotation=currentState();if(!selected.size){showError('请先选择seg');return}let centerId=null;if(CENTER_ROLES.has(role)){const selectedValue=$('centerSelect').value;const center=annotation.manual_centers.find(value=>String(value.center_id)===selectedValue);if(!center){showError('center角色必须先选择人工center');return}centerId=center.center_id}for(const row of annotation.segment_roles)if(selected.has(row.global_idx)){row.role=role;row.center_id=centerId}syncCenters(annotation);touch(annotation);save();render()}function setScope(){const annotation=currentState(),start=parseIntegerText($('scopeStart').value),end=parseIntegerText($('scopeEnd').value),context=currentCase().context_range;if(start===null||end===null||start>end||start<context[0]||end>context[1]){showError('scope必须是context内的整数范围');render();return}annotation.scope=[start,end];annotation.boundary_after_segment_indices=annotation.boundary_after_segment_indices.filter(value=>value>=start&&value<end);syncCenters(annotation);touch(annotation);save();render()}function addBoundary(){const annotation=currentState(),input=parseIntegerText($('boundaryInput').value),values=selected.size?Array.from(selected):input===null?[]:[input];if(!values.length){showError('请选择seg或填写边界切点');return}for(const cut of values)if(!strictInteger(cut)||cut<annotation.scope[0]||cut>=annotation.scope[1]){showError('边界切点必须位于scope内部且不能在scope末端');return}annotation.boundary_after_segment_indices=sortedUnique(annotation.boundary_after_segment_indices.concat(values));syncCenters(annotation);touch(annotation);$('boundaryInput').value='';save();render()}function addCenter(){const annotation=currentState(),ids=annotation.manual_centers.map(center=>center.center_id),next=ids.length?Math.max(...ids)+1:0;annotation.manual_centers.push({center_id:next,member_global_indices:[],extension_global_indices:[]});touch(annotation);save();render();$('centerSelect').value=String(next)}function deleteCenter(){const annotation=currentState(),value=$('centerSelect').value,center=annotation.manual_centers.find(item=>String(item.center_id)===value);if(!center){showError('请选择要删除的人工center');return}annotation.manual_centers=annotation.manual_centers.filter(item=>item.center_id!==center.center_id);for(const row of annotation.segment_roles)if(row.center_id===center.center_id){row.role='unmarked';row.center_id=null}syncCenters(annotation);touch(annotation);save();render()}function fit(){const item=currentCase();if(!item)return;const usable=Math.max(120,$('viewport').clientWidth-90);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,item.context_range[1]-item.context_range[0]+1)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}function exportRole(){try{const documentPayload=makeDocument();validateDocument(documentPayload);const blob=new Blob([JSON.stringify(documentPayload,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),anchor=document.createElement('a');anchor.href=url;anchor.download='xauusd_l0_center_independence_role_annotations_v2.json';anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(error){showError('导出失败：'+safeText(error&&error.message))}}async function importRole(file){try{const object=JSON.parse(await file.text());validateDocument(object);replaceState(object)}catch(error){showError('导入失败：'+safeText(error&&error.message))}}validatePayload();load();$('prevCase').addEventListener('click',()=>move(-1));$('nextCase').addEventListener('click',()=>move(1));$('caseJump').addEventListener('keydown',event=>{if(event.key==='Enter')$('jumpCase').click()});$('jumpCase').addEventListener('click',()=>{const query=$('caseJump').value.trim();const target=cases.find(item=>item.case_id===query||String(item.main_range[0])+'-'+String(item.main_range[1])===query);if(target){currentIndex=cases.findIndex(item=>item.case_id===target.case_id);selected=new Set();render()}else showError('未找到该case id或范围')});$('zoom').addEventListener('input',event=>{zoomPx=event.target.valueAsNumber;draw()});$('zoomIn').addEventListener('click',()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()});$('zoomOut').addEventListener('click',()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()});$('fit').addEventListener('click',fit);for(const id of ['prices','segIds']){ $(id).addEventListener('input',draw);$(id).addEventListener('change',draw)}document.querySelectorAll('[data-role]').forEach(button=>button.addEventListener('click',()=>applyRole(button.dataset.role)));$('confirmCase').addEventListener('click',confirmCurrent);$('scopeStart').addEventListener('change',setScope);$('scopeEnd').addEventListener('change',setScope);$('addBoundary').addEventListener('click',addBoundary);$('boundaryInput').addEventListener('keydown',event=>{if(event.key==='Enter')addBoundary()});$('addCenter').addEventListener('click',addCenter);$('deleteCenter').addEventListener('click',deleteCenter);$('explanation').addEventListener('input',()=>{const annotation=currentState();annotation.explanation=$('explanation').value.slice(0,4000);touch(annotation);save()});$('exportRole').addEventListener('click',exportRole);$('importRole').addEventListener('change',event=>{const file=event.target.files&&event.target.files[0];if(file)importRole(file);event.target.value=''});const viewport=$('viewport');viewport.addEventListener('mousedown',event=>{if(event.target&&event.target.dataset&&event.target.dataset.segIndex!==undefined)return;dragging=true;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')});window.addEventListener('mousemove',event=>{if(!dragging)return;viewport.scrollLeft=scrollStart-(event.clientX-dragX)});window.addEventListener('mouseup',()=>{dragging=false;viewport.classList.remove('dragging')});viewport.addEventListener('wheel',event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx,mouse=event.clientX-viewport.getBoundingClientRect().left,anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse});window.addEventListener('resize',draw);render();
</script>
</body>
</html>
'''


def _legacy_role_ui_config() -> RoleReviewUiConfig:
    return RoleReviewUiConfig(
        title="XAUUSD L0 中枢独立性角色语义复核（9例）",
        payload_schema=ROLE_PAYLOAD_SCHEMA,
        export_schema=ROLE_EXPORT_SCHEMA,
        domain=DOMAIN,
        case_count=len(SAMPLE_RANGES),
        storage_namespace="chan_l0_center_independence_role_v2_",
        download_filename="xauusd_l0_center_independence_role_annotations_v2.json",
        source_sha_field="review_sha256",
        source_display_field="html_sha256",
        payload_validator=_validate_role_payload,
        document_validator=validate_role_annotation_document,
    )


def _role_extra_validation_js(config: RoleReviewUiConfig) -> str:
    """Return the opt-in checks used by the six-case structure review."""
    if not (
        config.require_valid_walks
        or config.require_center_within_walks
        or config.require_structure_judgement
    ):
        return ""
    return (
        "if(REQUIRE_STRUCTURE_JUDGEMENT&&!STRUCTURE_JUDGEMENTS.has(annotation.structure_judgement))"
        "throw new Error('structure_judgement无效');"
        "if(REQUIRE_VALID_WALKS){"
        "if(EXACT_BOUNDARY_COUNT!==null&&annotation.boundary_after_segment_indices.length!==EXACT_BOUNDARY_COUNT)"
        "throw new Error('边界数量不符合当前复核配置');"
        "if(EXACT_WALK_COUNT!==null&&annotation.walk_ranges.length!==EXACT_WALK_COUNT)"
        "throw new Error('走势数量不符合当前复核配置');"
        "for(const walk of annotation.walk_ranges){if(!Array.isArray(walk)||walk.length!==2||"
        "!strictInteger(walk[0])||!strictInteger(walk[1])||walk[1]<walk[0]||"
        "walk[1]-walk[0]+1<3||(walk[1]-walk[0]+1)%2===0)throw new Error('walk必须连续奇数且不少于3段')}"
        "if(REQUIRE_CENTER_WITHIN_WALKS)for(const center of annotation.manual_centers){const ids=sortedUnique(["
        "...(center.member_global_indices||[]),...(center.extension_global_indices||[]) ]);"
        "if(ids.length&&!annotation.walk_ranges.some(walk=>ids[0]>=walk[0]&&ids[ids.length-1]<=walk[1]))"
        "throw new Error('center必须完整落在一个editable walk内')}}"
    )


def _replace_exact_once(template: str, target: str, replacement: str) -> str:
    """Replace one named template binding and fail closed on drift."""
    count = template.count(target)
    if count != 1:
        raise ValueError(
            f"role HTML template target expected exactly once: {target!r}; got {count}"
        )
    return template.replace(target, replacement, 1)


def _parameterize_role_template(
    payload: Mapping[str, Any],
    config: RoleReviewUiConfig,
) -> str:
    """Fill named placeholders in the shared role template.

    The source template remains one implementation.  The replacements below
    only bind schema/manifest/UI configuration; they never alter a generated
    artifact after it is written.
    """
    template = ROLE_HTML_TEMPLATE
    # Turn the legacy literals in the JS contract into explicit template
    # placeholders.  Every binding is required exactly once so a future
    # template drift cannot silently produce a misleading review artifact.
    template = _replace_exact_once(
        template,
        "['case_id','range','scope','segment_roles','manual_centers','boundary_after_segment_indices','walk_ranges','explanation','timestamp']",
        "__ROLE_ANNOTATION_KEYS__",
    )
    template = _replace_exact_once(
        template,
        "!same(data.domain,[4229,5717])",
        "!same(data.domain,__ROLE_DOMAIN__)",
    )
    template = _replace_exact_once(
        template,
        "data.cases.length!==9",
        "data.cases.length!==__ROLE_VALIDATE_CASE_COUNT__",
    )
    template = _replace_exact_once(
        template,
        "ranges.size!==9",
        "ranges.size!==__ROLE_RANGE_CASE_COUNT__",
    )
    template = _replace_exact_once(
        template,
        "data.source.review_sha256!==FROZEN_REVIEW_SHA",
        "data.source.__ROLE_SOURCE_SHA_FIELD__!==FROZEN_REVIEW_SHA",
    )
    template = _replace_exact_once(
        template,
        "data.source.html_sha256.slice(0,12)",
        "data.source.__ROLE_SOURCE_DISPLAY_FIELD__.slice(0,12)",
    )
    template = _replace_exact_once(
        template,
        "xauusd_l0_center_independence_role_annotations_v2.json",
        "__ROLE_DOWNLOAD_FILENAME__",
    )
    # Extra strict checks are no-ops for the legacy config and active for the
    # six-case structure config.
    template = _replace_exact_once(
        template,
        "if(typeof annotation.explanation!=='string'",
        "__ROLE_EXTRA_VALIDATION__if(typeof annotation.explanation!=='string'",
    )
    # Highlight a blocked candidate and draw the candidate/manual seed cuts in
    # separate colors while retaining the legacy mechanical/editable layers.
    if config.require_valid_walks:
        template = _replace_exact_once(
            template,
            "for(const boundary of item.mechanical_boundaries||[]){const bx=x(boundary.endpoint_global_idx+1);",
            "for(const blocked of item.blocked_walks||[]){const bounds=blocked.range||[];if(bounds.length===2){svg.append(svgEl('rect',{x:x(bounds[0]),y:top,width:Math.max(1,x(bounds[1]+1)-x(bounds[0])),height:height-top-bottom,fill:'#ef4444',opacity:.12}));}}for(const boundary of item.mechanical_boundaries||[]){const bx=x(boundary.endpoint_global_idx+1);",
        )
        template = _replace_exact_once(
            template,
            "for(const cut of annotation.boundary_after_segment_indices){const bx=x(cut+1);",
            "for(const boundary of item.candidate_boundaries||[]){const bx=x(boundary.endpoint_global_idx+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#f472b6','stroke-width':1.5,'stroke-dasharray':'2 3'}))}for(const cut of (item.annotation_seed&&item.annotation_seed.boundary_after_segment_indices)||[]){const bx=x(cut+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#fbbf24','stroke-width':2,'stroke-dasharray':'1 4'}))}for(const cut of annotation.boundary_after_segment_indices){const bx=x(cut+1);",
        )
    # The generic config adds a structure judgement control without changing
    # the old page layout when the control markup is empty.
    if config.structure_judgement_control:
        template = _replace_exact_once(
            template,
        "$('explanation').value=annotation.explanation||'';",
        "$('explanation').value=annotation.explanation||'';if($('structureJudgement'))$('structureJudgement').value=annotation.structure_judgement||'';",
        )
    template = _replace_exact_once(
        template,
        "annotation.confirmed=true;annotation.timestamp",
        "__ROLE_CONFIRM_VALIDATION__annotation.confirmed=true;annotation.timestamp",
    )
    template = _replace_exact_once(
        template,
        "function reviewed(annotation){return annotation.confirmed===true&&scopeComplete(annotation)}",
        "__ROLE_REVIEWED_FUNCTION__",
    )
    if config.structure_judgement_control:
        template = _replace_exact_once(
            template,
        "$('confirmCase').addEventListener('click',confirmCurrent);",
        "if($('structureJudgement'))$('structureJudgement').addEventListener('change',event=>{const annotation=currentState();annotation.structure_judgement=event.target.value;touch(annotation);save();render()});$('confirmCase').addEventListener('click',confirmCurrent);",
        )
    replacements = {
        "__ROLE_TITLE__": config.title,
        "__ROLE_HEADING__": config.title,
        "__ROLE_PROGRESS_CASE_COUNT__": str(int(config.case_count)),
        "__ROLE_VALIDATE_CASE_COUNT__": str(int(config.case_count)),
        "__ROLE_RANGE_CASE_COUNT__": str(int(config.case_count)),
        "__ROLE_DOMAIN__": json.dumps(list(config.domain), separators=(",", ":")),
        "__ROLE_PAYLOAD_SCHEMA__": config.payload_schema,
        "__ROLE_EXPORT_SCHEMA__": config.export_schema,
        "__ROLE_VALUES__": json.dumps(list(config.role_values), ensure_ascii=False, separators=(",", ":")),
        "__ROLE_CENTER_VALUES__": json.dumps(list(config.center_role_values), ensure_ascii=False, separators=(",", ":")),
        "__ROLE_REQUIRE_STRUCTURE_JUDGEMENT__": json.dumps(config.require_structure_judgement),
        "__ROLE_STRUCTURE_JUDGEMENTS__": json.dumps(list(config.structure_judgements), ensure_ascii=False, separators=(",", ":")),
        "__ROLE_REQUIRE_VALID_WALKS__": json.dumps(config.require_valid_walks),
        "__ROLE_EXACT_WALK_COUNT__": "null" if config.exact_walk_count is None else str(int(config.exact_walk_count)),
        "__ROLE_EXACT_BOUNDARY_COUNT__": "null" if config.exact_boundary_count is None else str(int(config.exact_boundary_count)),
        "__ROLE_REQUIRE_CENTER_WITHIN_WALKS__": json.dumps(config.require_center_within_walks),
        "__ROLE_FULL_CONFIRMATION_VALIDATION__": json.dumps(config.full_confirmation_validation),
        "__ROLE_STORAGE_NAMESPACE__": config.storage_namespace,
        "__ROLE_SOURCE_SHA_FIELD__": config.source_sha_field,
        "__ROLE_SOURCE_DISPLAY_FIELD__": config.source_display_field,
        "__ROLE_ANNOTATION_KEYS__": json.dumps(list(config.annotation_keys), ensure_ascii=False, separators=(",", ":")),
        "__ROLE_STRUCTURE_JUDGEMENT_CONTROL__": config.structure_judgement_control,
        "__ROLE_EXTRA_VALIDATION__": _role_extra_validation_js(config),
        "__ROLE_CONFIRM_VALIDATION__": (
            "try{const candidate=clone(annotation);candidate.confirmed=true;"
            "validateConfirmedCase(candidate,currentCase());}catch(error){"
            "showError('确认失败：'+safeText(error&&error.message));return;}"
            if config.full_confirmation_validation
            else (
                "if(REQUIRE_STRUCTURE_JUDGEMENT&&!STRUCTURE_JUDGEMENTS.has(annotation.structure_judgement))"
                "{showError('请先选择结构判断');return;}"
                if config.require_structure_judgement
                else ""
            )
        ),
        "__ROLE_REVIEWED_FUNCTION__": (
            "function reviewed(annotation){if(FULL_CONFIRMATION_VALIDATION&&annotation.confirmed===true){"
            "const item=caseById.get(annotation&&annotation.case_id);if(!item)return false;"
            "try{validateConfirmedCase(annotation,item)}catch(error){return false;}}"
            "return annotation.confirmed===true&&scopeComplete(annotation)&&"
            "(!REQUIRE_STRUCTURE_JUDGEMENT||STRUCTURE_JUDGEMENTS.has(annotation.structure_judgement))}"
            if config.full_confirmation_validation
            else "function reviewed(annotation){return annotation.confirmed===true&&scopeComplete(annotation)}"
        ),
        "__ROLE_DOWNLOAD_FILENAME__": config.download_filename,
    }
    for key, value in replacements.items():
        template = _replace_exact_once(template, key, value)
    remaining = sorted(set(re.findall(r"__ROLE_[A-Z0-9_]+__", template)))
    allowed = {"__ROLE_PAYLOAD__", "__ROLE_REVIEW_SHA__", "__ROLE_MANIFEST_SHA__"}
    unexpected = [value for value in remaining if value not in allowed]
    if unexpected:
        raise ValueError(f"role HTML template未绑定placeholder: {unexpected}")
    return template


def render_role_annotation_html(
    payload: Mapping[str, Any],
    config: RoleReviewUiConfig,
) -> str:
    """Render a role-review payload with the shared strict UI template."""
    if config.payload_validator is not None:
        config.payload_validator(payload)
    else:
        _validate_generic_role_payload(
            payload,
            exact_walk_count=config.exact_walk_count,
            exact_boundary_count=config.exact_boundary_count,
            require_center_within_walks=config.require_center_within_walks,
        )
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    encoded = encoded.replace("</", "<\\/")
    source = payload.get("source") if isinstance(payload, Mapping) else None
    source_sha = source.get(config.source_sha_field) if isinstance(source, Mapping) else ""
    manifest_sha = payload.get("case_immutable_manifest_sha256", "")
    template = _parameterize_role_template(payload, config)
    template = _replace_exact_once(template, "__ROLE_PAYLOAD__", encoded)
    template = _replace_exact_once(template, "__ROLE_REVIEW_SHA__", str(source_sha or ""))
    template = _replace_exact_once(template, "__ROLE_MANIFEST_SHA__", str(manifest_sha or ""))
    remaining = sorted(set(re.findall(r"__ROLE_[A-Z0-9_]+__", template)))
    if remaining:
        raise ValueError(f"role HTML render存在未绑定placeholder: {remaining}")
    return template


def render_role_html(payload: Mapping[str, Any]) -> str:
    """Preserve the old nine-case entry point on the shared renderer."""
    return render_role_annotation_html(payload, _legacy_role_ui_config())


def main_role() -> int:
    payload = _build_role_payload()
    ROLE_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    ROLE_OUTPUT.write_text(render_role_html(payload), encoding="utf-8")
    print(
        f"output={ROLE_OUTPUT} schema={payload['schema_version']} cases={len(payload['cases'])} "
        f"manifest={payload['case_immutable_manifest_sha256']} bytes={ROLE_OUTPUT.stat().st_size}"
    )
    return 0


def main() -> int:
    payload = _build_payload()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render_html(payload), encoding="utf-8")
    print(
        f"output={OUTPUT} cases={len(payload['cases'])} "
        f"manifest={payload['case_immutable_manifest_sha256']} bytes={OUTPUT.stat().st_size}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
