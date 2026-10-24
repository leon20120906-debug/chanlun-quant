"""Generate the frozen 11-case L0 center-role residual review page.

The page is an offline annotation aid.  Previous A/B/C answers are used only
to freeze the residual case IDs before this payload is built; they are never
embedded in the page and are not production inputs.
"""

from __future__ import annotations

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
from scripts.audit import generate_l0_center_conflict_manual_review_html as conflict_source  # noqa: E402


SCHEMA_VERSION = "chan_l0_center_role_residual_review_v1"
EXPORT_SCHEMA = "chan_l0_center_role_residual_annotations_v1"
DOMAIN = (4229, 5717)
CONFLICT_REVIEW_PATH = (
    ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
)
COVERAGE_PATH = (
    ROOT / "rengong" / "xauusd_l0_center_independence_role_annotations_v2.json"
)
OUTPUT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_center_role_residual_review_11_20260901.html"
)

EXPECTED_CASE_IDS = (
    "manual-59-4536-4542",
    "manual-106-4803-4813",
    "manual-110-4837-4845",
    "manual-116-4877-4887",
    "manual-137-5004-5010",
    "manual-172-5213-5225",
    "manual-176-5241-5247",
    "manual-179-5256-5264",
    "manual-193-5334-5340",
    "manual-194-5341-5349",
    "manual-213-5440-5446",
)

# These are the only conflict-review cases already covered by the earlier
# role-v2 questionnaire.  The other six role-v2 IDs are legitimate there but
# do not belong to the 62-case conflict-review population.
COVERAGE_CASE_IDS = (
    "manual-17-4308-4316",
    "manual-21-4328-4334",
    "manual-169-5190-5196",
)
KNOWN_ROLE_REVIEW_CASE_IDS = frozenset(
    {
        "manual-17-4308-4316",
        "manual-189-5310-5318",
        "manual-248-5640-5646",
        "manual-169-5190-5196",
        "manual-74-4629-4635",
        "manual-136-4997-5003",
        "manual-21-4328-4334",
        "manual-94-4739-4751",
        "manual-190-5319-5325",
    }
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


def _validate_coverage_payload(payload: Mapping[str, Any]) -> None:
    cases = payload.get("cases")
    if not isinstance(cases, list):
        raise ValueError("coverage cases缺失")
    seen: set[str] = set()
    for row in cases:
        if not isinstance(row, Mapping) or not isinstance(row.get("case_id"), str):
            raise ValueError("coverage case_id缺失")
        case_id = str(row["case_id"])
        if case_id in seen:
            raise ValueError("coverage case_id重复")
        if case_id not in KNOWN_ROLE_REVIEW_CASE_IDS:
            raise ValueError("coverage包含未知case_id")
        seen.add(case_id)


def _coverage_case_ids(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Return coverage identity only; no answer or role field is inspected."""
    _validate_coverage_payload(payload)
    present = {str(row["case_id"]) for row in payload["cases"]}
    return tuple(case_id for case_id in COVERAGE_CASE_IDS if case_id in present)


def _review_rows(payload: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    cases = payload.get("cases")
    if not isinstance(cases, list):
        raise ValueError("conflict review cases缺失")
    output: dict[str, Mapping[str, Any]] = {}
    for row in cases:
        if not isinstance(row, Mapping) or not isinstance(row.get("case_id"), str):
            raise ValueError("conflict review case无效")
        case_id = str(row["case_id"])
        if case_id in output:
            raise ValueError("conflict review case_id重复")
        output[case_id] = row
    return output


def _default_annotation(case_id: str, main_range: Sequence[int], segment_ids: Sequence[int]) -> dict[str, Any]:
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


def _case_view(source_case: Mapping[str, Any]) -> dict[str, Any]:
    case_id = str(source_case["case_id"])
    main_range = [int(value) for value in source_case["main_range"]]
    context_range = [int(value) for value in source_case["context_range"]]
    segments = [
        role_ui._segment_view(row)
        for row in source_case.get("segments") or []
        if isinstance(row, Mapping)
    ]
    segment_ids = [int(row["global_idx"]) for row in segments]
    if segment_ids != list(range(context_range[0], context_range[1] + 1)):
        raise ValueError(f"case {case_id} context segment不连续")
    mechanical_boundaries = [
        {
            "endpoint_global_idx": int(row["endpoint_global_idx"]),
            "source_layer": str(row.get("source_layer") or ""),
        }
        for row in source_case.get("mechanical_boundaries") or []
        if isinstance(row, Mapping) and row.get("endpoint_global_idx") is not None
    ]
    return {
        "case_id": case_id,
        "main_range": main_range,
        "context_range": context_range,
        "segments": segments,
        "mechanical_boundaries": mechanical_boundaries,
        "default_annotation": _default_annotation(case_id, main_range, segment_ids),
    }


def _immutable_case_view(case: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "case_id": str(case["case_id"]),
        "range": [int(value) for value in case["main_range"]],
        "context_range": [int(value) for value in case["context_range"]],
        "segments": json.loads(json.dumps(case["segments"])),
        "mechanical_boundaries": json.loads(json.dumps(case["mechanical_boundaries"])),
    }


def _ui_config() -> role_ui.RoleReviewUiConfig:
    control = (
        '<label>结构判断 <select id="structureJudgement">'
        '<option value="uncertain">确实无法判断</option>'
        '<option value="manual_partition_valid_after_role_correction">'
        "人工边界正确，但机器角色标注错误</option>"
        '<option value="manual_boundaries_need_adjustment">'
        "人工边界需要调整</option>"
        '<option value="production_conflict_confirmed">'
        "排除 connector/leave 后仍有 ≥9 段中枢或两个中枢 [DD,GG] 重叠</option>"
        "</select></label>"
        '<span class="hint">请先按人工边界划分走势，再标注每个 seg 的角色；只有排除 connector/leave 后仍满足结构冲突时，才选“生产结构冲突”。</span>'
    )
    return role_ui.RoleReviewUiConfig(
        title="XAUUSD L0 中枢角色与走势边界残差复核（11例）",
        payload_schema=SCHEMA_VERSION,
        export_schema=EXPORT_SCHEMA,
        domain=DOMAIN,
        case_count=len(EXPECTED_CASE_IDS),
        storage_namespace="chan_l0_center_role_residual_v1_",
        download_filename="xauusd_l0_center_role_residual_annotations_v1.json",
        source_sha_field="conflict_review_sha256",
        source_display_field="conflict_review_sha256",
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


def _build_payload() -> dict[str, Any]:
    review = _load_json(CONFLICT_REVIEW_PATH)
    review_by_id = _review_rows(review)
    missing = [case_id for case_id in EXPECTED_CASE_IDS if case_id not in review_by_id]
    if missing:
        raise ValueError(f"conflict review缺少冻结case: {missing}")
    for case_id in EXPECTED_CASE_IDS:
        if review_by_id[case_id].get("choice") not in {"A", "B", "C"}:
            raise ValueError(f"conflict review case尚未完成: {case_id}")

    coverage = _load_json(COVERAGE_PATH)
    covered = _coverage_case_ids(coverage)
    if covered != COVERAGE_CASE_IDS:
        raise ValueError("coverage未包含全部冻结case_id")
    if set(covered) & set(EXPECTED_CASE_IDS):
        raise ValueError("residual case仍与旧role复核重叠")

    geometry = conflict_source._build_payload()
    geometry_by_id = {
        str(case["case_id"]): case
        for case in geometry.get("cases") or []
        if isinstance(case, Mapping)
    }
    cases = [_case_view(geometry_by_id[case_id]) for case_id in EXPECTED_CASE_IDS]
    if [case["main_range"] for case in cases] != sorted(
        [case["main_range"] for case in cases], key=lambda value: (value[0], value[1])
    ):
        raise ValueError("residual case未按主范围排序")

    manifest = [_immutable_case_view(case) for case in cases]
    manifest_hash = role_ui._manifest_hash(manifest)
    source = {
        "conflict_review": CONFLICT_REVIEW_PATH.relative_to(ROOT).as_posix(),
        "conflict_review_sha256": _sha256(CONFLICT_REVIEW_PATH),
        "coverage_review": COVERAGE_PATH.relative_to(ROOT).as_posix(),
        "coverage_review_sha256": _sha256(COVERAGE_PATH),
        "coverage_case_ids": list(covered),
        "production_use": False,
    }
    storage_material = role_ui._canonical_json(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": manifest_hash,
            "conflict_review": source["conflict_review_sha256"],
            "coverage_review": source["coverage_review_sha256"],
        }
    )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "export_schema_version": EXPORT_SCHEMA,
        "title": "XAUUSD L0 中枢角色与走势边界残差复核（11例）",
        "symbol": "XAUUSD",
        "base_level": "L0",
        "domain": list(DOMAIN),
        "source": source,
        "selection": {
            "basis": "completed_conflict_review_vs_complete_walk_internal_center_disagreement",
            "selected_case_ids": list(EXPECTED_CASE_IDS),
            "excluded_coverage_case_ids": list(covered),
            "manual_labels_embedded": False,
        },
        "case_immutable_manifest": manifest,
        "case_immutable_manifest_sha256": manifest_hash,
        "storage_fingerprint": hashlib.sha256(storage_material).hexdigest()[:24],
        "rules": {
            "walk": "continuous odd segment count, at least 3, with no upper maximum",
            "center": "member plus extension count must be below 9",
            "overlap": "compare member-only complete DD/GG between centers",
            "connector_leave": "excluded from DD/GG and center effective member count",
            "purpose": "offline residual annotation only; never a production case rule",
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
        raise ValueError("residual payload schema不匹配")
    if payload.get("export_schema_version") != EXPORT_SCHEMA:
        raise ValueError("residual export schema不匹配")
    if payload.get("domain") != list(DOMAIN):
        raise ValueError("residual payload domain不匹配")
    cases = payload.get("cases")
    if not isinstance(cases, list):
        raise ValueError("residual payload cases缺失")
    try:
        expected_manifest = [_immutable_case_view(case) for case in cases]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("residual payload immutable manifest无法重建") from exc
    if payload.get("case_immutable_manifest") != expected_manifest:
        raise ValueError("residual payload immutable manifest与case内容不一致")
    source = payload.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("residual source缺失")
    if source.get("conflict_review_sha256") != _sha256(CONFLICT_REVIEW_PATH):
        raise ValueError("residual source conflict review hash漂移")
    if source.get("coverage_review_sha256") != _sha256(COVERAGE_PATH):
        raise ValueError("residual source coverage hash漂移")
    if source.get("coverage_case_ids") != list(COVERAGE_CASE_IDS):
        raise ValueError("residual source coverage case集合不匹配")
    selection = payload.get("selection")
    if not isinstance(selection, Mapping) or (
        selection.get("basis")
        != "completed_conflict_review_vs_complete_walk_internal_center_disagreement"
        or selection.get("selected_case_ids") != list(EXPECTED_CASE_IDS)
        or selection.get("manual_labels_embedded") is not False
    ):
        raise ValueError("residual selection冻结信息无效")
    if not isinstance(cases, list) or [case.get("case_id") for case in cases] != list(EXPECTED_CASE_IDS):
        raise ValueError("residual case顺序或集合不匹配")
    forbidden = {"original_choice", "choice", "prediction", "truth", "conflict_pairs"}
    if forbidden & set(payload):
        raise ValueError("residual payload包含旧标签")
    for case in cases:
        if not isinstance(case, Mapping) or forbidden & set(case):
            raise ValueError("residual case包含旧标签")
    role_ui._validate_generic_role_payload(
        payload,
        require_center_within_walks=True,
    )


def _validate_annotation(annotation: Mapping[str, Any], case: Mapping[str, Any]) -> None:
    role_ui._validate_generic_role_annotation(
        annotation,
        case,
        require_center_within_walks=True,
    )


def make_role_annotation_document(
    payload: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    _validate_payload(payload)
    return role_ui.make_role_annotation_document_generic(
        payload,
        rows,
        require_center_within_walks=True,
    )


def validate_role_annotation_document(
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    _validate_payload(payload)
    return role_ui.validate_role_annotation_document_generic(
        document,
        payload,
        require_center_within_walks=True,
    )


def _replace_html_once(
    html: str,
    target: str,
    replacement: str,
    *,
    label: str,
) -> str:
    """Apply one local UI patch and fail closed if the shared template drifts."""
    count = html.count(target)
    if count != 1:
        raise ValueError(f"residual HTML {label} expected once, got {count}")
    return html.replace(target, replacement, 1)


def render_role_annotation_html(payload: Mapping[str, Any]) -> str:
    html = role_ui.render_role_annotation_html(payload, _ui_config())
    legacy_line = (
        "addLine(box,'原人工choice',item.original_choice===null?'未标注':"
        "(item.original_choice||'未知'));"
    )
    if html.count(legacy_line) != 1:
        raise ValueError("shared role template旧标签行发生漂移")
    html = html.replace(legacy_line, "", 1)
    delete_boundary_fragment = (
        "annotation.boundary_after_segment_indices="
        "annotation.boundary_after_segment_indices.filter(value=>value!==cut);"
        "touch(annotation);save();render()"
    )
    if html.count(delete_boundary_fragment) != 1:
        raise ValueError("shared role template删除边界处理发生漂移")
    html = html.replace(
        delete_boundary_fragment,
        "annotation.boundary_after_segment_indices="
        "annotation.boundary_after_segment_indices.filter(value=>value!==cut);"
        "syncCenters(annotation);touch(annotation);save();render()",
        1,
    )

    # Keep the three boundary sources visually independent on this residual
    # page.  The shared role template already draws machine and user-added
    # cuts, but it has no notion of this page's frozen main_range boundary.
    old_machine_label_count = html.count("机械边界")
    if old_machine_label_count != 3:
        raise ValueError(
            "shared role template机械边界文案数量发生漂移: "
            f"{old_machine_label_count}"
        )
    html = html.replace("机械边界", "机器边界")

    html = _replace_html_once(
        html,
        '<span><i class="sw" style="background:#60a5fa"></i>机器边界</span>',
        (
            '<span><i class="sw" style="border-top:3px solid #fbbf24;height:0"></i>'
            "原人工边界</span>"
            '<span><i class="sw" style="border-top:2px dashed #60a5fa;height:0"></i>'
            "机器边界</span>"
            '<span><i class="sw" style="border-top:2px dashed #67e8a4;height:0"></i>'
            "人工修正边界</span>"
        ),
        label="boundary legend",
    )

    html = _replace_html_once(
        html,
        "addLine(box,'scope',annotation.scope[0]+'–'+annotation.scope[1]);",
        (
            "addLine(box,'scope',annotation.scope[0]+'–'+annotation.scope[1]);"
            "addLine(box,'原人工边界','起点：before seg '+item.main_range[0]+"
            "'；终点：after seg '+item.main_range[1]);"
        ),
        label="original boundary summary",
    )
    html = _replace_html_once(
        html,
        "addLine(box,'机器边界',(item.mechanical_boundaries||[]).map(value=>value.endpoint_global_idx+' · '+(value.source_layer||'无source_layer')).join('；')||'无');",
        (
            "addLine(box,'机器边界',(item.mechanical_boundaries||[]).map(value=>value.endpoint_global_idx+' · '+(value.source_layer||'无source_layer')).join('；')||'无');"
            "addLine(box,'人工修正边界',(annotation.boundary_after_segment_indices||[]).map(value=>'after seg '+value).join('；')||'无');"
        ),
        label="manual correction boundary summary",
    )

    # Draw a final, independent marker rail above the price plot.  The rail
    # is deliberately appended after every segment, center, boundary and
    # endpoint label, so no plot object can hide these three boundary sources.
    html = _replace_html_once(
        html,
        "svg.append(labels);$('priceLabelCount').textContent=",
        (
            "svg.append(labels);"
            "const markerTop=3,markerBottom=32;"
            "svg.append(svgEl('rect',{x:x(start),y:2,width:Math.max(1,x(end+1)-x(start)),"
            "height:markerBottom-1,fill:'#0b2033',stroke:'#365a76','stroke-width':1}));"
            "const markerDefs=["
            "{kind:'original',index:mainStart,label:'原起',color:'#fbbf24',"
            "dash:'',width:4,labelY:11},"
            "{kind:'original',index:mainEnd+1,label:'原终',color:'#fbbf24',"
            "dash:'',width:4,labelY:11},"
            "...(item.mechanical_boundaries||[]).map(boundary=>({"
            "kind:'machine',index:boundary.endpoint_global_idx+1,label:'机',"
            "color:'#60a5fa',dash:'4 3',width:2.2,labelY:21})),"
            "...(annotation.boundary_after_segment_indices||[]).map(cut=>({"
            "kind:'manual',index:cut+1,label:'修',color:'#67e8a4',"
            "dash:'7 3',width:2.2,labelY:31}))];"
            "const markerGroups=new Map();"
            "for(const marker of markerDefs){const group=markerGroups.get(marker.index)||[];"
            "group.push(marker);markerGroups.set(marker.index,group);}"
            "for(const marker of markerDefs){const group=markerGroups.get(marker.index)||[],"
            "collision=group.length>1,offset=collision?"
            "({original:-4,machine:0,manual:4}[marker.kind]||0):0,"
            "bx=x(marker.index)+offset;"
            "svg.append(svgEl('line',{x1:bx,y1:markerTop,x2:bx,y2:markerBottom,"
            "stroke:'#06131f','stroke-width':marker.width+3,opacity:.95}));"
            "svg.append(svgEl('line',{x1:bx,y1:markerTop,x2:bx,y2:markerBottom,"
            "stroke:marker.color,'stroke-width':marker.width,"
            "...(marker.dash?{'stroke-dasharray':marker.dash}: {})}));"
            "svg.append(svgEl('text',{x:bx,y:marker.labelY,fill:marker.color,"
            "'font-size':9,'font-weight':'700','font-family':'KaiTi,楷体,Times New Roman,serif',"
            "'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f',"
            "'stroke-width':3},marker.label));}"
            "$('priceLabelCount').textContent="
        ),
        label="final boundary marker rail",
    )
    html = _replace_html_once(
        html,
        "function draw(){const item=currentCase(),annotation=currentState();if(!item||!annotation)return;const viewport=",
        "function draw(){const item=currentCase(),annotation=currentState();if(!item||!annotation)return;const mainStart=item.main_range[0],mainEnd=item.main_range[1];const viewport=",
        label="main_range marker coordinates",
    )
    if any(token in html.lower() for token in ("original_choice", "prediction", "truth", "choice")):
        raise ValueError("residual HTML泄漏旧标签")
    return html


def main() -> int:
    payload = _build_payload()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(render_role_annotation_html(payload), encoding="utf-8")
    print(
        f"output={OUTPUT_PATH} schema={payload['schema_version']} "
        f"cases={len(payload['cases'])} bytes={OUTPUT_PATH.stat().st_size}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
