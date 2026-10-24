from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from scripts.audit import analyze_l0_center_conflict_review_outcomes as analyzer


ROOT = Path(__file__).resolve().parents[2]
REVIEW_PATH = ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
HTML_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd2400_L0_to_L1_partition_20260829_after_connector.html"
)


@pytest.fixture(scope="module")
def outcomes() -> dict:
    review = json.loads(REVIEW_PATH.read_text(encoding="utf-8"))
    html_payload = analyzer.load_html_payload(HTML_PATH)
    return analyzer.analyze(
        review,
        html_payload,
        review_path=REVIEW_PATH,
        annotation_source_html_path=HTML_PATH,
    )


def _write_candidate_html(source_path: Path, target_path: Path, payload: dict) -> None:
    text = source_path.read_text(encoding="utf-8")
    marker = '<script id="payload" type="application/json">'
    start = text.index(marker) + len(marker)
    end = text.index("</script>", start)
    target_path.write_text(
        text[:start]
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + text[end:],
        encoding="utf-8",
    )


def _assert_replacement_window_is_contiguous(
    payload: dict,
    *,
    window_start: int,
    window_end: int,
    expected_spans: tuple[tuple[int, int], ...],
) -> None:
    walk_units = sorted(
        [
            unit
            for unit in payload["units"]
            if unit.get("unit_type") == "walk"
        ],
        key=lambda unit: (int(unit["global_start"]), int(unit["global_end"])),
    )
    replacement = [
        unit
        for unit in walk_units
        if int(unit["global_start"]) >= window_start
        and int(unit["global_end"]) <= window_end
    ]
    assert [
        (int(unit["global_start"]), int(unit["global_end"]))
        for unit in replacement
    ] == list(expected_spans)
    assert all(
        int(left["global_end"]) < int(right["global_start"])
        for left, right in zip(walk_units, walk_units[1:])
    )
    assert all(
        int(left["global_end"]) + 1 == int(right["global_start"])
        for left, right in zip(replacement, replacement[1:])
    )
    left_units = [unit for unit in walk_units if int(unit["global_end"]) < window_start]
    right_units = [unit for unit in walk_units if int(unit["global_start"]) > window_end]
    assert left_units and right_units and replacement
    assert int(left_units[-1]["global_end"]) + 1 == int(
        replacement[0]["global_start"]
    )
    assert int(replacement[-1]["global_end"]) + 1 == int(
        right_units[0]["global_start"]
    )
    unit_ids = {
        int(unit["final_unit_id"])
        for unit in walk_units
    }
    next_source_ids = {
        int(segment["source_final_unit_id"])
        for segment in payload["next_segments"]
    }
    assert next_source_ids <= unit_ids
    assert {
        int(unit["final_unit_id"])
        for unit in replacement
    } <= next_source_ids


def test_review_json_source_and_baseline_gate_are_data_driven(outcomes):
    assert outcomes["schema_version"] == "l0_center_conflict_review_outcomes_v1"
    assert outcomes["source"]["manual_sha256"]
    assert outcomes["source"]["html_sha256"]
    assert outcomes["source"]["review_sha256"]
    assert outcomes["source"]["review_schema_version"] == analyzer.REVIEW_SCHEMA
    assert outcomes["source"]["fingerprint"] == "8b2fbeaec45c26a6058d2377"
    assert outcomes["source"]["annotation_source_html"]["payload_bound"] is True
    assert outcomes["source"]["candidate_html"]["status"] == "not evaluated"
    assert outcomes["source"]["clean_gold_identity_status"] == "baseline_only"

    metrics = outcomes["metrics"]
    assert metrics["total_cases"] == 62
    assert metrics["reviewed_cases"] == 61
    assert metrics["excluded_choice_none_cases"] == 1
    assert metrics["choice_counts"] == {"A": 54, "B": 1, "C": 6}

    # These are current snapshot observations, not production acceptance
    # assertions.  The future target is exposed by evaluate_gold_gate below.
    assert metrics["A"]["current_mechanical_full_range_exact_count"] == 0
    assert metrics["B_plus_C"]["old_full_range_not_retained_count"] == 7
    assert metrics["B_plus_C"]["old_full_range_retained_count"] == 0
    assert metrics["C"]["boundary_exact_count"] == 7
    assert metrics["C"]["boundary_within_plus_minus_2_count"] == 16

    unreviewed = [case for case in outcomes["cases"] if case["choice"] is None]
    assert len(unreviewed) == 1
    assert unreviewed[0]["included_in_metrics"] is False


def test_center_pair_diagnostics_and_non_enforcing_targets(outcomes):
    required_center = {
        "stop_reason",
        "next_core",
        "takeover_start",
        "takeover_side",
        "connector_global_indices",
        "leave_global_indices",
        "direction",
        "dd",
        "gg",
        "dd_gg",
        "mechanical_boundaries",
        "source_layers",
    }
    required_pair = {
        "stop_reason",
        "next_core",
        "takeover_start",
        "takeover_side",
        "gap",
        "connector_global_indices",
        "leave_global_indices",
        "direction",
        "dd_gg",
        "mechanical_boundaries",
        "source_layers",
    }
    center_count = pair_count = 0
    for case in outcomes["cases"]:
        for center in case["centers"]:
            center_count += 1
            assert required_center <= set(center)
        for pair in case["conflict_pairs"]:
            pair_count += 1
            assert required_pair <= set(pair)
            assert pair["gap"]["member_gap_count"] == pair["member_gap_count"]
            assert pair["gap"]["global_indices"] == pair["gap_global_indices"]
            assert pair["source_layers"]
    assert center_count > 0
    assert pair_count == 64

    gate = analyzer.evaluate_gold_gate(outcomes)
    assert gate["enforced"] is False
    assert gate["status"] == "diagnostic_only"
    assert gate["checks"]["A_full_range_exact"]["minimum"] == 43
    assert gate["checks"]["A_full_range_exact"]["denominator"] == 54
    assert gate["checks"]["B_plus_C_old_full_range_not_retained"]["minimum"] == 7
    assert gate["checks"]["B_plus_C_old_full_range_not_retained"]["denominator"] == 7
    assert gate["checks"]["C_revised_boundary_complete"]["observed"] == 0
    assert gate["checks"]["C_revised_boundary_complete"]["minimum"] == 6
    assert gate["checks"]["C_revised_boundary_complete"]["denominator"] == 6
    assert gate["checks"]["clean_gold_exact"]["observed"] == 118
    assert gate["checks"]["clean_gold_exact"]["denominator"] == 195
    assert gate["checks"]["clean_gold_within_plus_minus_2"]["observed"] == 174
    assert gate["checks"]["clean_gold_full_range_exact"]["observed"] == 96
    assert gate["overall_pass"] is False


def test_review_and_annotation_payload_bindings_reject_tampering():
    review = json.loads(REVIEW_PATH.read_text(encoding="utf-8"))
    html_payload = analyzer.load_html_payload(HTML_PATH)

    deleted_case = copy.deepcopy(review)
    deleted_case["cases"].pop()
    with pytest.raises(ValueError, match="payload|62例|集合"):
        analyzer.validate_review_source(
            deleted_case,
            review_path=REVIEW_PATH,
            annotation_source_html_path=HTML_PATH,
        )

    fake_payload = copy.deepcopy(html_payload)
    fake_payload["schema_version"] = "fake-mechanical-payload"
    with pytest.raises(ValueError, match="payload|schema_version"):
        analyzer.analyze(
            review,
            fake_payload,
            review_path=REVIEW_PATH,
            annotation_source_html_path=HTML_PATH,
        )


def test_c_complete_boundary_gate_blocks_bad_candidate(outcomes):
    bad_candidate = copy.deepcopy(outcomes)
    bad_candidate["metrics"]["C"]["boundary_complete_case_count"] = 0
    gate = analyzer.evaluate_gold_gate(bad_candidate)
    c_check = gate["checks"]["C_revised_boundary_complete"]
    assert c_check["denominator"] == outcomes["metrics"]["C"]["case_count"]
    assert c_check["passed"] is False
    assert gate["overall_pass"] is False


def test_real_candidate_is_mechanical_input_and_overcut_is_rejected(outcomes, tmp_path):
    annotation_payload = analyzer.load_html_payload(HTML_PATH)
    candidate_payload = copy.deepcopy(annotation_payload)

    # Build an actual candidate artifact whose target case has the three gold
    # endpoints plus one extra cut.  The gate must reject it by cardinality;
    # no report metric is edited by this test.
    candidate_units = []
    removed_unit_ids = set()
    for unit in candidate_payload["units"]:
        if (
            unit.get("unit_type") == "walk"
            and 5000 <= int(unit.get("global_end", -1)) <= 5014
        ):
            removed_unit_ids.add(int(unit.get("final_unit_id")))
            continue
        candidate_units.append(unit)
    synthetic_spans = ((4997, 5003), (5004, 5006), (5007, 5010), (5011, 5013))
    synthetic_units = []
    synthetic_next_segments = []
    for unit_id, (start, end) in enumerate(synthetic_spans, start=900000):
        direction = "up" if unit_id % 2 == 0 else "down"
        synthetic_units.append(
            {
                "unit_type": "walk",
                "final_unit_id": unit_id,
                "global_start": start,
                "global_end": end,
                "segment_count": end - start + 1,
                "direction": direction,
                "source_layer": "test_overcut_candidate",
                "status": "confirmed",
                "status_reason": "",
                "block_reason": "",
                "audit_status": "pass",
                "audit_issue_types": [],
                "projects_to_formal_l1": False,
                "connector_global_indices": [],
                "leave_global_indices": [],
            }
        )
        synthetic_next_segments.append(
            {
                "idx": unit_id,
                "global_start": start,
                "global_end": end,
                "direction": direction,
                "is_sure": True,
                "confirmation_status": "confirmed",
                "formal": True,
                "source_final_unit_id": unit_id,
                "source_final_unit_label": f"test-{start}-{end}",
                "source_blocked": False,
            }
        )
    candidate_units.extend(synthetic_units)
    candidate_payload["units"] = candidate_units
    candidate_payload["next_segments"] = [
        segment
        for segment in candidate_payload["next_segments"]
        if int(segment.get("source_final_unit_id", -1)) not in removed_unit_ids
    ] + synthetic_next_segments
    _assert_replacement_window_is_contiguous(
        candidate_payload,
        window_start=4997,
        window_end=5013,
        expected_spans=synthetic_spans,
    )
    candidate_path = tmp_path / "candidate-overcut.html"
    _write_candidate_html(HTML_PATH, candidate_path, candidate_payload)

    candidate_outcomes = analyzer.analyze(
        json.loads(REVIEW_PATH.read_text(encoding="utf-8")),
        annotation_payload,
        review_path=REVIEW_PATH,
        annotation_source_html_path=HTML_PATH,
        candidate_html_path=candidate_path,
        candidate_html_payload=candidate_payload,
    )
    target = next(
        case
        for case in candidate_outcomes["cases"]
        if case["case_id"] == "manual-137-5004-5010"
    )
    assert candidate_outcomes["source"]["mechanical_input_role"] == "candidate_html"
    assert target["mechanical"]["mechanical_endpoints"] == [5003, 5006, 5010, 5013]
    assert target["boundary_match"]["exact_cardinality"] is False
    assert target["boundary_match"]["complete_matching_mode"] == "exact_endpoint_set"
    assert target["boundary_match"]["exact_distance_scope"] == "matched_pairs_only"
    assert target["boundary_match"]["complete"] is False

    clean = candidate_outcomes["metrics"]["clean_gold_reference"]
    assert set(clean["metric_statuses"].values()) == {"not evaluated"}
    candidate_gate = candidate_outcomes["gate"]
    assert candidate_gate["checks"]["clean_gold_exact"]["status"] == "not evaluated"
    assert candidate_gate["checks"]["clean_gold_exact"]["observed"] is None
    assert candidate_gate["overall_pass"] is False

    # A same-cardinality candidate with one boundary more than two segments
    # away must also fail strict C completeness.
    far_payload = copy.deepcopy(annotation_payload)
    far_removed_ids = set()
    far_units = []
    for unit in far_payload["units"]:
        if (
            unit.get("unit_type") == "walk"
            and int(unit.get("global_start", 10**9)) <= 5450
            and int(unit.get("global_end", -1)) >= 5436
        ):
            far_removed_ids.add(int(unit.get("final_unit_id")))
            continue
        far_units.append(unit)
    far_spans = ((5436, 5443), (5444, 5450), (5451, 5451))
    far_synthetic_units = []
    far_synthetic_next_segments = []
    for unit_id, (start, end) in enumerate(far_spans, start=910000):
        far_synthetic_units.append(
            {
                "unit_type": "walk",
                "final_unit_id": unit_id,
                "global_start": start,
                "global_end": end,
                "segment_count": end - start + 1,
                "direction": "up",
                "source_layer": "test_wrong_boundary_candidate",
                "status": "confirmed",
                "status_reason": "",
                "block_reason": "",
                "audit_status": "pass",
                "audit_issue_types": [],
                "projects_to_formal_l1": False,
                "connector_global_indices": [],
                "leave_global_indices": [],
            }
        )
        far_synthetic_next_segments.append(
            {
                "idx": unit_id,
                "global_start": start,
                "global_end": end,
                "direction": "up",
                "is_sure": True,
                "confirmation_status": "confirmed",
                "formal": True,
                "source_final_unit_id": unit_id,
                "source_final_unit_label": f"test-wrong-{start}-{end}",
                "source_blocked": False,
            }
        )
    far_units.extend(far_synthetic_units)
    far_payload["units"] = far_units
    far_payload["next_segments"] = [
        segment
        for segment in far_payload["next_segments"]
        if int(segment.get("source_final_unit_id", -1)) not in far_removed_ids
    ] + far_synthetic_next_segments
    _assert_replacement_window_is_contiguous(
        far_payload,
        window_start=5436,
        window_end=5451,
        expected_spans=far_spans,
    )
    far_path = tmp_path / "candidate-wrong-boundary.html"
    _write_candidate_html(HTML_PATH, far_path, far_payload)
    far_outcomes = analyzer.analyze(
        json.loads(REVIEW_PATH.read_text(encoding="utf-8")),
        annotation_payload,
        review_path=REVIEW_PATH,
        annotation_source_html_path=HTML_PATH,
        candidate_html_path=far_path,
        candidate_html_payload=far_payload,
    )
    far_target = next(
        case
        for case in far_outcomes["cases"]
        if case["case_id"] == "manual-213-5440-5446"
    )
    assert far_target["mechanical"]["mechanical_endpoints"] == [5443, 5450]
    assert far_target["boundary_match"]["exact_cardinality"] is True
    assert far_target["boundary_match"]["exact_endpoint_set"] is False
    assert far_target["boundary_match"]["ordered_match_count"] == 1
    assert far_target["boundary_match"]["complete_matching_mode"] == "exact_endpoint_set"
    assert far_target["boundary_match"]["complete"] is False
    assert far_outcomes["gate"]["checks"]["C_revised_boundary_complete"]["passed"] is False
