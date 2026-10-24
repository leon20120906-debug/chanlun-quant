"""Generate the frozen eight-case same-GGDD-producer role review page.

This artifact is an offline annotation aid.  The current algorithm geometry
is built first; the manual partition is read only to attach the yellow cuts.
Nothing exported by this page is consumed by production code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit import generate_l0_center_independence_review_html as role_ui  # noqa: E402


SCHEMA_VERSION = "chan_l0_same_ggdd_producer_role_review_v1"
EXPORT_SCHEMA = "chan_l0_same_ggdd_producer_role_annotations_v1"
DEFAULT_REPORT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "manual_gold_after_unchanged_parent_minimal_five_child_prefix_20260904.json"
)
DEFAULT_MANUAL = ROOT / "rengong" / "xauusd_l0_manual_partition (18).json"
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_same_ggdd_producer_role_review_8_20260904.html"
)
CASE_SPECS = (
    ("target-4739-4751", 4739, 4751, "target"),
    ("control-3434-3446", 3434, 3446, "control"),
    ("control-3870-3882", 3870, 3882, "control"),
    ("control-3936-3948", 3936, 3948, "control"),
    ("control-3944-3954", 3944, 3954, "control"),
    ("control-4294-4304", 4294, 4304, "control"),
    ("control-4792-4802", 4792, 4802, "control"),
    ("control-4931-4941", 4931, 4941, "control"),
)
EXPECTED_CASE_IDS = tuple(item[0] for item in CASE_SPECS)
STRUCTURE_JUDGEMENTS = (
    "manual_partition_valid_after_role_correction",
    "manual_boundaries_need_adjustment",
    "uncertain",
)
CONTEXT_RADIUS = 4


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _root_rows(path: Path) -> list[dict[str, Any]]:
    payload = _load_json(path)
    raw_rows = payload.get("segments")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ValueError("L0 input segments缺失")
    output: list[dict[str, Any]] = []
    for global_idx, raw in enumerate(raw_rows, start=1):
        if not isinstance(raw, Mapping):
            raise ValueError("L0 input segment不是对象")
        p1 = float(raw["p1"])
        p2 = float(raw["p2"])
        output.append(
            {
                "global_idx": global_idx,
                "t1": str(raw.get("t1") or ""),
                "t2": str(raw.get("t2") or ""),
                "p1": p1,
                "p2": p2,
                "low": min(p1, p2),
                "high": max(p1, p2),
                "direction": "up" if p2 > p1 else "down",
                "is_sure": raw.get("is_sure"),
            }
        )
    return output


def _default_annotation(
    case_id: str,
    main_range: Sequence[int],
    segment_ids: Sequence[int],
) -> dict[str, Any]:
    start, end = (int(value) for value in main_range)
    return {
        "case_id": case_id,
        "range": [start, end],
        "scope": [start, end],
        "segment_roles": [
            {"global_idx": int(index), "role": "unmarked", "center_id": None}
            for index in segment_ids
        ],
        "manual_centers": [],
        "boundary_after_segment_indices": [],
        "walk_ranges": [[start, end]],
        "structure_judgement": "uncertain",
        "explanation": "",
        "confirmed": False,
        "timestamp": None,
    }


def _machine_boundaries(
    algorithm_ranges: Sequence[Mapping[str, Any]], start: int, end: int
) -> list[dict[str, Any]]:
    rows = [
        row
        for row in algorithm_ranges
        if int(row.get("start", -1)) >= start and int(row.get("end", -1)) <= end
    ]
    if [(int(row["start"]), int(row["end"])) for row in rows] != [
        (start, int(rows[0]["end"])) if rows else (-1, -1),
        *[(int(row["start"]), int(row["end"])) for row in rows[1:]],
    ]:
        raise ValueError(f"case {start}-{end} algorithm range起点不匹配")
    if len(rows) != 3 or int(rows[-1]["end"]) != end:
        raise ValueError(f"case {start}-{end} 必须恰含三个完整机器走势")
    for left, right in zip(rows, rows[1:]):
        if int(left["end"]) + 1 != int(right["start"]):
            raise ValueError(f"case {start}-{end} 机器走势不连续")
    return [
        {
            "endpoint_global_idx": int(row["end"]),
            "source_layer": str(row.get("source_layer") or ""),
        }
        for row in rows[:-1]
    ]


def _detector_centers(
    manual_ranges: Sequence[Mapping[str, Any]], start: int, end: int
) -> list[dict[str, Any]]:
    source = next(
        (
            row
            for row in manual_ranges
            if int(row.get("start", -1)) == start and int(row.get("end", -1)) == end
        ),
        None,
    )
    if source is None:
        return []
    output: list[dict[str, Any]] = []
    for center_id, row in enumerate(source.get("center_role_details") or []):
        price = row.get("member_only_dd_gg") or {}
        if price.get("dd") is None or price.get("gg") is None:
            continue
        output.append(
            {
                "center_id": center_id,
                "start_seg_idx": int(row["detector_start_seg_idx"]),
                "end_seg_idx": int(row["detector_end_seg_idx"]),
                "count": int(row.get("effective_member_count") or 0),
                "dd": float(price["dd"]),
                "gg": float(price["gg"]),
            }
        )
    return output


def _immutable_case_view(case: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(
        json.dumps(
            {
                "case_id": case["case_id"],
                "range": case["main_range"],
                "context_range": case["context_range"],
                "segments": case["segments"],
                "mechanical_boundaries": case["mechanical_boundaries"],
                "manual_boundary_after_segment_indices": case[
                    "manual_boundary_after_segment_indices"
                ],
                "detector_centers": case["detector_centers"],
                "case_kind": case["case_kind"],
            }
        )
    )


def _build_payload(
    report_path: Path = DEFAULT_REPORT,
    manual_path: Path = DEFAULT_MANUAL,
) -> dict[str, Any]:
    # Build all machine geometry before opening the manual partition.
    report = _load_json(report_path)
    runner = report.get("runner")
    if not isinstance(runner, Mapping):
        raise ValueError("report runner缺失")
    input_path = Path(str(runner.get("input_path") or ""))
    root_rows = _root_rows(input_path)
    algorithm_ranges = report.get("algorithm_ranges")
    manual_ranges = report.get("manual_ranges")
    if not isinstance(algorithm_ranges, list) or not isinstance(manual_ranges, list):
        raise ValueError("report ranges缺失")

    machine_cases: list[dict[str, Any]] = []
    for case_id, start, end, case_kind in CASE_SPECS:
        context_start = max(1, start - CONTEXT_RADIUS)
        context_end = min(len(root_rows), end + CONTEXT_RADIUS)
        segments = [
            role_ui._segment_view(root_rows[index - 1])
            for index in range(context_start, context_end + 1)
        ]
        machine_cases.append(
            {
                "case_id": case_id,
                "case_kind": case_kind,
                "main_range": [start, end],
                "context_range": [context_start, context_end],
                "segments": segments,
                "mechanical_boundaries": _machine_boundaries(
                    algorithm_ranges, start, end
                ),
                "detector_centers": _detector_centers(manual_ranges, start, end),
                "blocked_walks": [{"range": [start, end]}],
            }
        )

    manual = _load_json(manual_path)
    raw_boundaries = manual.get("boundary_after_segment_indices")
    if not isinstance(raw_boundaries, list) or any(
        isinstance(value, bool) or not isinstance(value, int) for value in raw_boundaries
    ):
        raise ValueError("manual boundary列表无效")
    boundaries = sorted(set(int(value) for value in raw_boundaries))

    cases: list[dict[str, Any]] = []
    for case in machine_cases:
        start, end = case["main_range"]
        context_start, context_end = case["context_range"]
        internal = [value for value in boundaries if start <= value < end]
        display = [value for value in boundaries if context_start <= value < context_end]
        segment_ids = [int(row["global_idx"]) for row in case["segments"]]
        case["manual_boundary_after_segment_indices"] = internal
        case["annotation_seed"] = {
            "boundary_after_segment_indices": display,
        }
        case["default_annotation"] = _default_annotation(
            str(case["case_id"]), case["main_range"], segment_ids
        )
        cases.append(case)

    manifest = [_immutable_case_view(case) for case in cases]
    manifest_hash = role_ui._manifest_hash(manifest)
    source = {
        "report": report_path.resolve().as_posix(),
        "report_sha256": _sha256(report_path),
        "manual_partition": manual_path.resolve().as_posix(),
        "manual_partition_sha256": _sha256(manual_path),
        "root_l0": input_path.resolve().as_posix(),
        "root_l0_sha256": _sha256(input_path),
        "production_use": False,
    }
    storage_material = role_ui._canonical_json(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": manifest_hash,
            "sources": source,
        }
    )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "export_schema_version": EXPORT_SCHEMA,
        "title": "XAUUSD L0 同一 GGDD producer 角色复核（8例）",
        "symbol": "XAUUSD",
        "base_level": "L0",
        "domain": [min(item[1] for item in CASE_SPECS), max(item[2] for item in CASE_SPECS)],
        "source": source,
        "selection": {
            "basis": "one_same_producer_positive_and_seven_similar_manual_controls",
            "selected_case_ids": list(EXPECTED_CASE_IDS),
            "manual_data_usage": "yellow_boundaries_only",
        },
        "case_immutable_manifest": manifest,
        "case_immutable_manifest_sha256": manifest_hash,
        "storage_fingerprint": hashlib.sha256(storage_material).hexdigest()[:24],
        "rules": {
            "question": "黄色线是当前人工切点；它们是否全部保持不变？",
            "center": "member plus extension count must be 3..8",
            "connector_leave": "excluded from DD/GG and effective center count",
            "purpose": "offline role evidence only; never a production case rule",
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


def _validate_payload(payload: Mapping[str, Any]) -> None:
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("same-GGDD payload schema不匹配")
    if payload.get("export_schema_version") != EXPORT_SCHEMA:
        raise ValueError("same-GGDD export schema不匹配")
    cases = payload.get("cases")
    if not isinstance(cases, list) or [case.get("case_id") for case in cases] != list(EXPECTED_CASE_IDS):
        raise ValueError("same-GGDD case顺序或集合不匹配")
    if payload.get("source", {}).get("production_use") is not False:
        raise ValueError("same-GGDD artifact不得用于生产")
    expected_manifest = [_immutable_case_view(case) for case in cases]
    if payload.get("case_immutable_manifest") != expected_manifest:
        raise ValueError("same-GGDD immutable manifest漂移")
    role_ui._validate_generic_role_payload(payload, require_center_within_walks=True)


def _validate_annotation(annotation: Mapping[str, Any], case: Mapping[str, Any]) -> None:
    role_ui._validate_generic_role_annotation(
        annotation, case, require_center_within_walks=True
    )
    judgement = annotation.get("structure_judgement")
    if judgement not in STRUCTURE_JUDGEMENTS:
        raise ValueError("same-GGDD structure judgement无效")
    for center in annotation.get("manual_centers") or []:
        size = len(center["member_global_indices"]) + len(
            center["extension_global_indices"]
        )
        if not 3 <= size <= 8:
            raise ValueError("人工中枢 member+extension 必须为3到8段")
    if annotation.get("confirmed") and judgement == "uncertain":
        raise ValueError("确认案例前必须选择保持或修改人工切点")
    if (
        judgement == "manual_partition_valid_after_role_correction"
        and annotation.get("boundary_after_segment_indices")
    ):
        raise ValueError("选择保持黄色人工切点时不能再提交绿色替代切点")


def make_role_annotation_document(
    payload: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    document = role_ui.make_role_annotation_document_generic(
        payload, rows, require_center_within_walks=True
    )
    validate_role_annotation_document(document, payload)
    return document


def validate_role_annotation_document(
    document: Mapping[str, Any], payload: Mapping[str, Any]
) -> dict[str, Any]:
    validated = role_ui.validate_role_annotation_document_generic(
        document, payload, require_center_within_walks=True
    )
    case_by_id = {case["case_id"]: case for case in payload["cases"]}
    for annotation in document["cases"]:
        _validate_annotation(annotation, case_by_id[annotation["case_id"]])
    return validated


def _ui_config(payload: Mapping[str, Any]) -> role_ui.RoleReviewUiConfig:
    domain = tuple(int(value) for value in payload["domain"])
    control = (
        '<label>黄色线是你当前人工切点。它们是否全部保持不变？ '
        '<select id="structureJudgement">'
        '<option value="uncertain">请选择</option>'
        '<option value="manual_partition_valid_after_role_correction">保持黄色人工切点</option>'
        '<option value="manual_boundaries_need_adjustment">需要修改人工切点</option>'
        "</select></label>"
        '<span class="hint">保持：只标 seg 角色和人工中枢，不加绿色线；修改：用绿色线给出完整替代切点。connector/leave 不计入中枢 DD/GG。</span>'
    )
    return role_ui.RoleReviewUiConfig(
        title="XAUUSD L0 同一 GGDD producer 角色复核（8例）",
        payload_schema=SCHEMA_VERSION,
        export_schema=EXPORT_SCHEMA,
        domain=(domain[0], domain[1]),
        case_count=len(CASE_SPECS),
        storage_namespace="chan_l0_same_ggdd_producer_role_v1_",
        download_filename="xauusd_l0_same_ggdd_producer_role_annotations_v1.json",
        source_sha_field="report_sha256",
        source_display_field="report_sha256",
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
        require_center_within_walks=True,
        full_confirmation_validation=True,
        structure_judgement_control=control,
        payload_validator=_validate_payload,
        document_validator=validate_role_annotation_document,
    )


def _replace_once(html: str, target: str, replacement: str, label: str) -> str:
    count = html.count(target)
    if count != 1:
        raise ValueError(f"same-GGDD HTML {label} expected once, got {count}")
    return html.replace(target, replacement, 1)


def render_role_annotation_html(payload: Mapping[str, Any]) -> str:
    html = role_ui.render_role_annotation_html(payload, _ui_config(payload))
    html = _replace_once(
        html,
        "if(typeof annotation.explanation!=='string'",
        (
            "for(const center of annotation.manual_centers){const effectiveCount="
            "center.member_global_indices.length+center.extension_global_indices.length;"
            "if(effectiveCount<3||effectiveCount>8)throw new Error('人工中枢 member+extension 必须为3到8段')}"
            "if(annotation.confirmed&&annotation.structure_judgement==='uncertain')"
            "throw new Error('确认前必须选择保持或修改人工切点');"
            "if(annotation.structure_judgement==='manual_partition_valid_after_role_correction'&&"
            "annotation.boundary_after_segment_indices.length)"
            "throw new Error('保持黄色人工切点时不能再提交绿色替代切点');"
            "if(typeof annotation.explanation!=='string'"
        ),
        "strict browser validation",
    )
    html = _replace_once(
        html,
        "addLine(box,'原人工choice',item.original_choice===null?'未标注':(item.original_choice||'未知'));",
        (
            "addLine(box,'案例性质',item.case_kind==='target'?'待解释正例':'相似人工反例');"
            "addLine(box,'黄色人工切点',(item.manual_boundary_after_segment_indices||[]).map(value=>'after seg '+value).join('；')||'无内部人工切点');"
        ),
        "case summary",
    )
    html = html.replace("机械边界", "机器边界")
    html = _replace_once(
        html,
        '<span><i class="sw" style="background:#60a5fa"></i>机器边界</span>',
        (
            '<span><i class="sw" style="border-top:3px dotted #fbbf24;height:0"></i>黄色人工切点</span>'
            '<span><i class="sw" style="border-top:2px dashed #60a5fa;height:0"></i>蓝色机器切点</span>'
            '<span><i class="sw" style="border-top:2px dashed #67e8a4;height:0"></i>绿色替代切点</span>'
        ),
        "boundary legend",
    )
    forbidden = ("A/B/C", "原人工choice")
    if any(token in html for token in forbidden):
        raise ValueError("same-GGDD HTML仍含抽象旧选项")
    return html


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--manual", type=Path, default=DEFAULT_MANUAL)
    parser.add_argument("--html-out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    payload = _build_payload(args.report, args.manual)
    args.html_out.parent.mkdir(parents=True, exist_ok=True)
    args.html_out.write_text(render_role_annotation_html(payload), encoding="utf-8")
    print(
        f"output={args.html_out} schema={payload['schema_version']} "
        f"cases={len(payload['cases'])} bytes={args.html_out.stat().st_size}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
