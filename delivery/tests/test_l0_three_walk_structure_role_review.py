from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.audit import generate_l0_center_independence_review_html as ui
from scripts.audit import generate_l0_three_walk_structure_role_review_html as generator


ROOT = Path(__file__).resolve().parents[2]


def _sample_case(case_id: str, start: int, *, blocked: str) -> dict:
    end = start + 12
    context = [start - 2, end + 2]
    rows = []
    for idx in range(context[0], context[1] + 1):
        p1 = float(idx)
        p2 = p1 + (0.5 if idx % 2 else -0.5)
        rows.append(
            {
                "global_idx": idx,
                "t1": f"t{idx}",
                "t2": f"t{idx + 1}",
                "p1": p1,
                "p2": p2,
                "low": min(p1, p2),
                "high": max(p1, p2),
                "direction": "up" if idx % 2 else "down",
            }
        )
    candidate_ranges = [[start, start + 2], [start + 3, start + 7], [start + 8, end]]
    red_range = list(candidate_ranges[0])
    annotation = {
        "case_id": case_id,
        "disputed_range": red_range,
        "decision": "D",
        "split_after_segment_indices": [],
        "derived_split_ranges": [],
        "corrected_range": None,
        "segment_roles": [
            {"global_idx": row["global_idx"], "role": "unmarked", "center_id": None}
            for row in rows
            if red_range[0] <= row["global_idx"] <= red_range[1]
        ],
        "manual_centers": [],
        "explanation": "",
        "confirmed": False,
        "timestamp": None,
    }
    walks = [
        {
            "role": role,
            "range": bounds,
            "segment_indices": list(range(bounds[0], bounds[1] + 1)),
            "direction": "up" if position % 2 == 0 else "down",
            "legal_status": "pass",
            "structure_violations": [blocked] if role == "left" else [],
            "blocked": role == "left",
            "detector_centers": [],
        }
        for position, (role, bounds) in enumerate(zip(("left", "middle", "right"), candidate_ranges))
    ]
    conflict = {
        "first_rejection_gate": "left_structure",
        "violations": [blocked],
        "blocked_walks": [
            {"position": 0, "role": "left", "range": candidate_ranges[0], "violations": [blocked]}
        ],
        "report_candidate_accepted": False,
    }
    return {
        "case_id": case_id,
        "main_range": [start, end],
        "context_range": context,
        "outer_ranges": [[context[0], start - 1], [end + 1, context[1]]],
        "current_partition": {"ranges": candidate_ranges, "lengths": [3, 5, 5], "source_layers": []},
        "candidate_partition": {
            "ranges": candidate_ranges,
            "lengths": [3, 5, 5],
            "boundary_after_segment_indices": [candidate_ranges[0][1], candidate_ranges[1][1]],
        },
        "conflict": conflict,
        "blocked_walks": conflict["blocked_walks"],
        "mechanical_walks": walks,
        "mechanical_window": {
            "range": [start, end],
            "walks": walks,
            "read_only": True,
        },
        "mechanical_boundaries": [],
        "candidate_boundaries": [],
        "detector_centers": [],
        "segments": rows,
        "overlapping_case_ids": [],
        "disputed_red_range": red_range,
        "red_range": red_range,
        "annotation_seed": {"status": "seeded_boundaries_only"},
        "default_annotation": annotation,
    }


@pytest.fixture()
def payload() -> dict:
    cases = [
        _sample_case(case_id, start, blocked="center_dd_gg_overlap")
        for case_id, start in zip(generator.EXPECTED_CANDIDATE_IDS, (3, 20, 25, 50, 70, 90))
    ]
    cases[1]["overlapping_case_ids"] = [cases[2]["case_id"]]
    cases[2]["overlapping_case_ids"] = [cases[1]["case_id"]]
    manifest = [
        {"case_id": case["case_id"], "range": list(case["main_range"])}
        for case in cases
    ]
    return {
        "schema_version": generator.SCHEMA_VERSION,
        "export_schema_version": generator.EXPORT_SCHEMA,
        "title": "synthetic six-case review",
        "symbol": "XAUUSD",
        "base_level": "L0",
        "as_of_root_idx": generator.AS_OF_ROOT_IDX,
        "domain": list(generator.DOMAIN),
        "source": {
            "rephase_report": "report.json",
            "rephase_report_sha256": "a" * 64,
            "root_l0_sha256": "b" * 64,
            "manual_seed_json": "manual.json",
            "manual_seed_sha256": "c" * 64,
        },
        "selection": {
            "basis": "frozen_candidate_id_manifest_before_manual_load",
            "candidate_ids": list(generator.EXPECTED_CANDIDATE_IDS),
            "expected_case_count": 6,
            "manual_influenced_selection": False,
        },
        "runner": {
            "as_of_root_idx": generator.AS_OF_ROOT_IDX,
            "classified_input_row_count": generator.AS_OF_ROOT_IDX,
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
        "case_immutable_manifest_sha256": ui._manifest_hash(manifest),
        "storage_fingerprint": "synthetic-fingerprint",
        "cases": cases,
    }


def test_fixed_six_manifest_and_report_facts():
    report = json.loads(
        generator.REPHASE_REPORT_PATH.read_text(encoding="utf-8-sig")
    )
    selected = generator._validate_selected_report(report)
    assert list(selected) == list(generator.EXPECTED_CANDIDATE_IDS)
    expected = {
        "w880:7-3-3": ("left_structure", "center_dd_gg_overlap"),
        "w905:5-5-9": ("right_structure", "center_segment_count_gte_9"),
        "w906:5-9-3": ("middle_structure", "center_segment_count_gte_9"),
        "w1004:7-3-5": ("left_structure", "center_dd_gg_overlap"),
        "w1135:5-5-9": ("right_structure", "center_dd_gg_overlap"),
        "w1141:3-9-7": ("middle_structure", "center_dd_gg_overlap"),
    }
    for candidate_id, (gate, violation) in expected.items():
        candidate = selected[candidate_id]
        assert candidate["first_rejection_gate"] == gate
        role = gate.split("_")[0]
        assert violation in candidate[f"{role}_structure_violations"]


def test_selected_report_rejects_duplicate_ids_and_unsafe_temporal_provenance():
    report = json.loads(
        generator.REPHASE_REPORT_PATH.read_text(encoding="utf-8-sig")
    )
    duplicate = copy.deepcopy(report)
    duplicate["candidates"].append(copy.deepcopy(duplicate["candidates"][0]))
    with pytest.raises(ValueError, match="candidate_id必须唯一"):
        generator._validate_selected_report(duplicate)

    unsafe = copy.deepcopy(report)
    unsafe["runner"]["mode"] = "incremental"
    with pytest.raises(ValueError, match="全量无状态"):
        generator._validate_selected_report(unsafe)

    future = copy.deepcopy(report)
    future["temporal_safety"]["future_data_used_for_candidate_generation"] = True
    with pytest.raises(ValueError, match="temporal_safety"):
        generator._validate_selected_report(future)


def test_v2_draft_export_is_strict_and_case_states_are_independent(payload):
    generator._validate_payload(payload)
    document = generator.make_role_annotation_document(payload)
    assert document["schema_version"] == generator.EXPORT_SCHEMA
    assert document["progress"] == {
        "total_cases": 6,
        "reviewed_cases": 0,
        "unreviewed_cases": 6,
        "complete": False,
    }
    assert generator.validate_role_annotation_document(document, payload) == document

    mutated = copy.deepcopy(document)
    mutated["cases"][0]["case_id"] = generator.EXPECTED_CANDIDATE_IDS[-1]
    with pytest.raises(ValueError):
        generator.validate_role_annotation_document(mutated, payload)

    first = payload["cases"][1]["default_annotation"]
    second = payload["cases"][2]["default_annotation"]
    first["explanation"] = "only case 905"
    assert second["explanation"] == ""


def test_unconfirmed_draft_can_be_saved_but_is_not_reviewed(payload):
    draft_payload = copy.deepcopy(payload)
    annotation = draft_payload["cases"][0]["default_annotation"]
    annotation["decision"] = "B"
    annotation["split_after_segment_indices"] = [3]
    annotation["derived_split_ranges"] = []
    document = generator.make_role_annotation_document(draft_payload)
    assert document["progress"]["reviewed_cases"] == 0
    assert generator.validate_role_annotation_document(document, draft_payload) == document


def test_manual_seed_changes_only_editable_boundaries(payload):
    before = copy.deepcopy(payload)
    manual = {
        "segments": [
            {"manual_segment_id": 1, "start_seg_idx": 20, "end_seg_idx": 22},
            {"manual_segment_id": 2, "start_seg_idx": 23, "end_seg_idx": 27},
            {"manual_segment_id": 3, "start_seg_idx": 28, "end_seg_idx": 32},
        ]
    }
    generator._apply_manual_seed(payload, manual)
    assert payload["case_immutable_manifest_sha256"] == before["case_immutable_manifest_sha256"]
    assert payload["cases"][1]["mechanical_walks"] == before["cases"][1]["mechanical_walks"]
    assert payload["cases"][1]["default_annotation"]["decision"] == "D"
    assert payload["cases"][1]["default_annotation"]["split_after_segment_indices"] == []
    assert payload["cases"][0]["default_annotation"] == before["cases"][0]["default_annotation"]


def test_v2_decision_contract_rejects_incomplete_confirmed_b_and_supports_long_b(payload):
    bad_count = copy.deepcopy(payload)
    annotation = bad_count["cases"][0]["default_annotation"]
    annotation["decision"] = "B"
    annotation["confirmed"] = True
    with pytest.raises(ValueError, match="split"):
        generator._validate_payload(bad_count)

    assert generator._v2_derived_walks([1, 15], [3, 6, 9, 12], name="B") == [
        [1, 3],
        [4, 6],
        [7, 9],
        [10, 12],
        [13, 15],
    ]


def test_v2_a_requires_complete_roles_center_and_nonoverlapping_ddgg(payload):
    valid = copy.deepcopy(payload)
    case = valid["cases"][0]
    annotation = case["default_annotation"]
    annotation["decision"] = "A"
    annotation["confirmed"] = True
    center_id = 0
    annotation["segment_roles"] = [
        {"global_idx": idx, "role": "center_member", "center_id": center_id}
        for idx in range(annotation["disputed_range"][0], annotation["disputed_range"][1] + 1)
    ]
    annotation["manual_centers"] = [
        {
            "center_id": center_id,
            "member_global_indices": [3, 4, 5],
            "extension_global_indices": [],
        }
    ]
    generator._validate_payload(valid)

    invalid = copy.deepcopy(valid)
    invalid["cases"][0]["default_annotation"]["manual_centers"][0]["member_global_indices"] = [3, 4]
    invalid["cases"][0]["default_annotation"]["segment_roles"][-1] = {
        "global_idx": 5,
        "role": "connector",
        "center_id": None,
    }
    with pytest.raises(ValueError, match="3..8"):
        generator._validate_payload(invalid)


def test_v2_c_is_one_corrected_range_and_other_decisions_are_empty(payload):
    valid = copy.deepcopy(payload)
    annotation = valid["cases"][0]["default_annotation"]
    annotation["decision"] = "C"
    annotation["corrected_range"] = [1, 3]
    annotation["confirmed"] = True
    generator._validate_payload(valid)

    invalid = copy.deepcopy(valid)
    invalid["cases"][0]["default_annotation"]["corrected_range"] = [1, 4]
    with pytest.raises(ValueError, match="odd"):
        generator._validate_payload(invalid)


def test_detector_extension_count_and_member_only_envelope():
    segments = {
        idx: {"idx": idx, "low": float(idx), "high": float(idx + 1)}
        for idx in range(1, 10)
    }
    fact = generator._center_fact(
        {"center_id": 0, "segment_indices": list(range(1, 10)), "zd": 3.0, "zg": 6.0},
        segment_by_idx=segments,
        detector_center_id="left:0",
    )
    assert fact["core_member_global_indices"] == [1, 2, 3]
    assert fact["extension_global_indices"] == list(range(4, 10))
    assert fact["effective_member_count"] == 9
    assert fact["member_only_dd_gg"] == {"dd": 1.0, "gg": 10.0}


def test_shared_renderer_has_structure_controls_and_safe_contract(payload):
    html = generator.render_role_annotation_html(payload)
    for token in (
        generator.SCHEMA_VERSION,
        generator.EXPORT_SCHEMA,
        'id="prices"',
        'id="segIds"',
        'id="decision"',
        "disputed_range",
        "decision",
        "split_after_segment_indices",
        "derived_split_ranges",
        "corrected_range",
        "segment_roles",
        "manual_centers",
        "mechanical_walks",
        "整图显示3个相邻候选走势，不是一个走势",
        "localStorage",
        "Times New Roman",
        "KaiTi",
        "#ef4444",
        "center_extension",
    ):
        assert token in html
    assert "innerHTML" not in html
    assert "eval(" not in html
    assert 'id="cCorrectedStart"' in html
    assert 'id="cPanel"' in html
    assert 'id="bPanel"' in html
    assert 'id="cBoundaryInput"' not in html
    assert "c_boundary_after_segment_indices" not in html
    assert "c_walk_ranges" not in html


def test_legacy_renderer_remains_available_and_separate():
    old_payload = ui._build_role_payload()
    html = ui.render_role_html(old_payload)
    assert "role-data" in html
    assert generator.SCHEMA_VERSION not in html


def _run_role_validation_prefix(
    html: str,
    tmp_path: Path,
    *,
    assert_invalid_rejected: bool = True,
) -> None:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js不可用，跳过生成HTML的JS启动契约")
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
    node_source = (
        "const document={getElementById:(id)=>id==='role-data'"
        f"?{{textContent:{json.dumps(role_data.group(1))}}}:null}};"
        f"{script_prefix}\nvalidatePayload();\n"
    )
    if assert_invalid_rejected:
        node_source += (
            "const invalid=JSON.parse(JSON.stringify(cases[0].default_annotation));"
            "invalid.confirmed=true;invalid.timestamp=1;let rejected=false;"
            "try{validateConfirmedCase(invalid,cases[0])}catch(error){rejected=true;}"
            "if(!rejected)throw new Error('invalid confirmed state was accepted');"
        )
    script_path = tmp_path / "role_validation_prefix.js"
    script_path.write_text(node_source, encoding="utf-8")
    result = subprocess.run(
        [node, str(script_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_generated_js_startup_contract_for_legacy_and_six_case(payload, tmp_path):
    _run_role_validation_prefix(generator.render_role_annotation_html(payload), tmp_path)
    legacy_payload = ui._build_role_payload()
    _run_role_validation_prefix(ui.render_role_html(legacy_payload), tmp_path)

    existing = (
        ROOT
        / "output"
        / "l0_l1_review_current_rules"
        / "xauusd_l0_center_independence_role_review_9_20260831.html"
    )
    if existing.exists():
        _run_role_validation_prefix(
            existing.read_text(encoding="utf-8-sig"),
            tmp_path,
        )
