from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.audit import generate_l0_three_walk_three_seg_neutral_review_html as generator


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def payload() -> dict[str, Any]:
    if not generator.ROLE_GATE_REPORT_PATH.exists() or not generator.INPUT_PATH.exists():
        pytest.skip("formal role-gate report or root L0 source is not present")
    return generator._build_payload()


def _walk_values(value: Any):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_values(item)


def test_fixed_nine_ids_seven_windows_and_registered_manifests(payload):
    assert payload["selection"]["candidate_ids"] == list(generator.EXPECTED_CANDIDATE_IDS)
    assert payload["selection"]["candidate_manifest_sha256"] == generator.SELECTED_CANDIDATE_MANIFEST_SHA256
    assert payload["selection"]["basis"] == "mechanical_gate_15_minus_previous_review_coverage_6"
    assert payload["selection"]["mechanical_gate_candidate_count"] == 15
    assert payload["selection"]["mechanical_gate_candidate_ids"] == list(generator.MECHANICAL_GATE_IDS)
    assert payload["selection"]["mechanical_gate_manifest_sha256"] == generator.MECHANICAL_GATE_ID_MANIFEST_SHA256
    assert payload["selection"]["queue_candidate_count"] == 9
    assert payload["selection"]["previously_reviewed_coverage"] == {
        "count": 6,
        "candidate_ids": list(generator.COVERAGE_CASE_IDS),
        "file_sha256": generator.COVERAGE_FILE_SHA256,
        "id_manifest_sha256": generator.COVERAGE_ID_MANIFEST_SHA256,
    }
    assert payload["case_immutable_manifest_sha256"] == generator.CASE_MANIFEST_SHA256
    assert payload["registered_case_manifest_sha256"] == generator.CASE_MANIFEST_SHA256
    assert len(payload["cases"]) == 9
    assert len({case["window_id"] for case in payload["cases"]}) == 7
    assert [case["case_id"] for case in payload["cases"]] == list(generator.EXPECTED_CANDIDATE_IDS)
    assert [case["case_id"] for case in payload["cases"]].count("w1136:5-3-9") == 1


def test_payload_has_no_manual_truth_or_gate_score_fields(payload):
    forbidden = {
        "labels",
        "truth",
        "prediction",
        "predictions",
        "gate_scores",
        "gate_statuses",
        "recomputed_gates",
        "true_positive",
        "false_positive",
        "false_negative",
        "true_negative",
        "tp",
        "fp",
        "fn",
        "tn",
    }
    assert all(
        key.lower() not in forbidden
        for row in _walk_values(payload)
        for key in row
    )
    encoded = json.dumps(payload, ensure_ascii=False)
    assert "partition_truth" not in encoded
    assert "gate_statuses" not in encoded


def test_selection_is_mechanical_and_ignores_report_labels(payload):
    report = generator._load_json(generator.ROLE_GATE_REPORT_PATH)
    gate = generator.mechanical_gate_candidates(report)
    selected = generator.selected_mechanical_candidates(report)
    mutated = copy.deepcopy(report)
    for row in mutated["candidates"]:
        row["labels"] = {"partition_truth": {"value": not bool(row.get("accepted"))}}
        if isinstance(row.get("labels"), dict):
            row["labels"]["decision"] = "C"
    selected_after = generator.selected_mechanical_candidates(mutated)
    assert len(gate) == 15
    assert [row["candidate_id"] for row in gate] == list(generator.MECHANICAL_GATE_IDS)
    assert [row["candidate_id"] for row in selected] == list(generator.EXPECTED_CANDIDATE_IDS)
    assert [row["candidate_id"] for row in selected_after] == list(generator.EXPECTED_CANDIDATE_IDS)
    assert generator.selected_candidate_manifest(selected)["sha256"] == generator.SELECTED_CANDIDATE_MANIFEST_SHA256


def test_mechanical_gate_near_miss_id_window_or_length_fails_closed(payload):
    report = generator._load_json(generator.ROLE_GATE_REPORT_PATH)
    candidate = next(row for row in report["candidates"] if row["candidate_id"] == generator.MECHANICAL_GATE_IDS[0])
    for mutation in ("candidate_id", "window_id", "length"):
        near = copy.deepcopy(candidate)
        if mutation == "candidate_id":
            near["candidate_id"] = "w999:7-3-3"
        elif mutation == "window_id":
            near["window_id"] = "w999"
        else:
            near["candidate_partition"]["lengths"][0] += 2
        assert generator._three_walk_neutral_b_and_d_gate(near) is False


def test_coverage_decision_flip_does_not_change_queue(payload):
    report = generator._load_json(generator.ROLE_GATE_REPORT_PATH)
    coverage = generator._load_json(generator.COVERAGE_PATH)
    ids = generator.coverage_case_ids(coverage)
    flipped = copy.deepcopy(coverage)
    for case in flipped["cases"]:
        case["decision"] = {"A": "B", "B": "C", "C": "D", "D": "A"}.get(case.get("decision"), "A")
        case["labels"] = {"truth": "flipped", "roles": []}
    assert generator.coverage_case_ids(flipped) == ids
    assert [row["candidate_id"] for row in generator.selected_mechanical_candidates(report, ids)] == list(
        generator.EXPECTED_CANDIDATE_IDS
    )


def test_c_requires_two_points_and_three_odd_ranges(payload):
    case = payload["cases"][0]
    start, end = case["main_range"]
    valid = copy.deepcopy(case["default_annotation"])
    valid.update(
        {
            "decision": "C",
            "split_after_segment_indices": [start + 2, start + 7],
            "derived_split_ranges": [
                [start, start + 2],
                [start + 3, start + 7],
                [start + 8, end],
            ],
            "confirmed": True,
            "timestamp": "2026-09-01T00:00:00+00:00",
        }
    )
    generator.validate_annotation(valid, case)

    incomplete = copy.deepcopy(valid)
    incomplete["split_after_segment_indices"] = [start + 2]
    incomplete["derived_split_ranges"] = []
    with pytest.raises(ValueError, match="two split points"):
        generator.validate_confirmed_case(incomplete, case)

    even = copy.deepcopy(valid)
    even["derived_split_ranges"][1] = [start + 3, start + 6]
    with pytest.raises(ValueError, match="derived_split_ranges"):
        generator.validate_annotation(even, case)


def test_confirmed_and_exported_timestamps_require_timezone(payload):
    case = payload["cases"][0]
    confirmed = copy.deepcopy(case["default_annotation"])
    confirmed.update(
        {
            "decision": "A",
            "confirmed": True,
            "timestamp": "2026-09-01T00:00:00+00:00",
        }
    )
    generator.validate_confirmed_case(confirmed, case)

    missing = copy.deepcopy(confirmed)
    missing["timestamp"] = ""
    with pytest.raises(ValueError, match="ISO8601"):
        generator.validate_annotation(missing, case)

    for invalid_timestamp in (
        "0000-01-01T00:00:00Z",
        "2026-02-30T00:00:00+00:00",
        "2026-09-01T25:00:00+00:00",
        "2026-09-01T00:00:00+24:00",
    ):
        invalid = copy.deepcopy(confirmed)
        invalid["timestamp"] = invalid_timestamp
        with pytest.raises(ValueError):
            generator.validate_annotation(invalid, case)

    unconfirmed = copy.deepcopy(case["default_annotation"])
    unconfirmed["timestamp"] = "2026-09-01T00:00:00+00:00"
    with pytest.raises(ValueError, match="timestamp"):
        generator.validate_annotation(unconfirmed, case)

    document = generator.make_annotation_document(payload)
    document["exported_at"] = "2026-09-01T00:00:00"
    with pytest.raises(ValueError, match="timezone"):
        generator.validate_annotation_document(document, payload)


def test_annotations_do_not_change_immutable_mechanical_manifest(payload):
    edited = copy.deepcopy(payload)
    annotation = edited["cases"][0]["default_annotation"]
    start = edited["cases"][0]["main_range"][0]
    annotation["decision"] = "C"
    annotation["split_after_segment_indices"] = [start + 2]
    annotation["explanation"] = "draft only"
    generator.validate_payload(edited)
    assert edited["case_immutable_manifest_sha256"] == payload["case_immutable_manifest_sha256"]
    assert edited["case_immutable_manifest"] == payload["case_immutable_manifest"]


def test_export_import_is_strict_and_progress_uses_confirmed_only(payload):
    document = generator.make_annotation_document(payload)
    assert document["schema_version"] == generator.EXPORT_SCHEMA
    assert document["progress"] == {
        "total_cases": 9,
        "reviewed_cases": 0,
        "unreviewed_cases": 9,
        "complete": False,
    }
    assert generator.validate_annotation_document(document, payload) == document

    mutated = copy.deepcopy(document)
    mutated["cases"][0]["case_id"] = generator.EXPECTED_CANDIDATE_IDS[-1]
    with pytest.raises(ValueError):
        generator.validate_annotation_document(mutated, payload)

    reversed_cases = copy.deepcopy(document)
    reversed_cases["cases"] = list(reversed(reversed_cases["cases"]))
    with pytest.raises(ValueError, match="case order"):
        generator.validate_annotation_document(reversed_cases, payload)

    source_mutated = copy.deepcopy(document)
    source_mutated["source"]["report_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        generator.validate_annotation_document(source_mutated, payload)


def _run_js_startup(html: str, tmp_path: Path) -> None:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is not available")
    role_data = re.search(
        r'<script id="role-data" type="application/json">(.*?)</script>',
        html,
        flags=re.DOTALL,
    )
    script = re.search(r"<script>\s*(const data=.*?)</script>", html, flags=re.DOTALL)
    assert role_data and script
    marker = "validatePayload();"
    script_prefix = script.group(1)
    assert marker in script_prefix
    script_prefix = script_prefix[: script_prefix.index(marker)]
    source = (
        "const elements={cBoundaryInput:{value:''},status:{textContent:'',className:''}};"
        "const document={getElementById:(id)=>id==='role-data'"
        f"?{{textContent:{json.dumps(role_data.group(1), ensure_ascii=False)}}}:elements[id]||null}};"
        f"{script_prefix}\nvalidatePayload();\n"
        "const invalid=JSON.parse(JSON.stringify(cases[0].default_annotation));"
        "invalid.confirmed=true;invalid.timestamp=1;let rejected=false;"
        "try{validateConfirmedCase(invalid,cases[0])}catch(error){rejected=true;}"
        "if(!rejected)throw new Error('invalid confirmed state was accepted');"
        "const invalidYear=JSON.parse(JSON.stringify(cases[0].default_annotation));"
        "invalidYear.confirmed=true;invalidYear.timestamp='0000-01-01T00:00:00Z';let yearRejected=false;"
        "try{validateConfirmedCase(invalidYear,cases[0])}catch(error){yearRejected=true;}"
        "if(!yearRejected)throw new Error('year zero timestamp was accepted');"
        "const reordered=makeDocument();reordered.cases.reverse();let orderRejected=false;"
        "try{validateDocument(reordered)}catch(error){orderRejected=true;}"
        "if(!orderRejected)throw new Error('reversed case order was accepted');"
        "const state=states.get(cases[0].case_id),scope=cases[0].main_range;"
        "state.decision='C';state.split_after_segment_indices=[scope[0]+2,scope[0]+5];"
        "state.derived_split_ranges=derive(scope,state.split_after_segment_indices);"
        "state.confirmed=true;state.timestamp='2026-09-01T00:00:00+00:00';"
        "const before=JSON.stringify(state);elements.cBoundaryInput.value=String(scope[0]+7);"
        "addBoundary();if(JSON.stringify(state)!==before)throw new Error('third C boundary mutated state');"
    )
    path = tmp_path / "neutral_validation_prefix.js"
    path.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [node, str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_generated_html_node_startup_and_payload_contract(payload, tmp_path):
    html = generator.render_role_annotation_html(payload)
    for token in (
        generator.SCHEMA_VERSION,
        generator.EXPORT_SCHEMA,
        'id="prices"',
        'id="segIds"',
        'id="decision"',
        'id="cBoundaryInput"',
        "localStorage",
        "current",
        "candidate",
        "rescue block",
        "KaiTi",
        "Times New Roman",
        "整图显示3个相邻候选走势，不是一个走势",
        "xPoint(seg.global_idx+1)",
        "xPoint(bounds[1]+1)",
    ):
        assert token in html
    assert "labels" not in html
    assert "gate_statuses" not in html
    _run_js_startup(html, tmp_path)
