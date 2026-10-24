"""Focused contract tests for the nine-case neutral annotation evaluator."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from typing import Any

import pytest

from scripts.audit import generate_l0_three_walk_three_seg_neutral_review_html as generator
from scripts.audit import analyze_l0_three_walk_three_seg_neutral_annotations as evaluator


def _payload() -> dict[str, Any]:
    return generator._build_payload()


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _document(payload: dict[str, Any], decisions: dict[str, str] | None = None, *, confirmed: set[str] | None = None) -> dict[str, Any]:
    decisions = decisions or {}
    confirmed = set(decisions) if confirmed is None else set(confirmed)
    doc = generator.make_annotation_document(payload)
    annotations = []
    for index, case in enumerate(payload["cases"]):
        annotation = deepcopy(case["default_annotation"])
        annotation["decision"] = decisions.get(case["case_id"], "D")
        if annotation["decision"] == "C":
            annotation = _c_annotation(payload, index)
        annotation["confirmed"] = case["case_id"] in confirmed
        annotation["timestamp"] = _timestamp() if annotation["confirmed"] else None
        annotations.append(annotation)
    doc["cases"] = annotations
    doc["progress"] = {
        "total_cases": len(annotations),
        "reviewed_cases": sum(row["confirmed"] for row in annotations),
        "unreviewed_cases": sum(not row["confirmed"] for row in annotations),
        "complete": all(row["confirmed"] for row in annotations),
    }
    generator.validate_annotation_document(doc, payload)
    return doc


def _c_annotation(payload: dict[str, Any], case_index: int = 0) -> dict[str, Any]:
    case = payload["cases"][case_index]
    main = case["main_range"]
    # Use a legal odd/odd/odd target.  The first case is deliberately [5,5,5]
    # so it cannot accidentally equal either frozen three-walk partition.
    points = [main[0] + 4, main[0] + 9]
    ranges = [
        [main[0], points[0]],
        [points[0] + 1, points[1]],
        [points[1] + 1, main[1]],
    ]
    annotation = deepcopy(case["default_annotation"])
    annotation.update(
        {
            "decision": "C",
            "split_after_segment_indices": points,
            "derived_split_ranges": ranges,
            "confirmed": True,
            "timestamp": _timestamp(),
        }
    )
    return annotation


def test_labels_are_positive_false_positive_or_unknown_and_only_precision_is_observed() -> None:
    payload = _payload()
    decisions = {case["case_id"]: "A" for case in payload["cases"]}
    decisions[payload["cases"][1]["case_id"]] = "B"
    decisions[payload["cases"][2]["case_id"]] = "C"
    decisions[payload["cases"][3]["case_id"]] = "D"
    confirmed = {case["case_id"] for case in payload["cases"][:4]}
    doc = _document(payload, decisions, confirmed=confirmed)
    doc["cases"][2] = _c_annotation(payload, 2)
    # C uses the same schema as the HTML export; validate again after replacing it.
    generator.validate_annotation_document(doc, payload)

    result = evaluator.evaluate_annotation_document(
        doc, payload=payload, lifecycle_report=_lifecycle(payload), strict_hash=False
    )

    assert result["status"] == "insufficient"
    assert result["candidate_observations"] == {"positive": 1, "false_positive": 2, "unknown": 6}
    assert result["metrics"]["observed_precision"] == pytest.approx(1 / 3)
    assert result["metrics"]["false_negatives"] is None
    assert result["metrics"]["recall"] is None
    assert result["metrics"]["accuracy"] is None
    assert result["recommendation"] == "insufficient"
    assert result["production_eligible"] is False


def test_same_main_range_conflicting_manual_targets_are_insufficient() -> None:
    payload = _payload()
    same_range = [index for index, case in enumerate(payload["cases"]) if case["main_range"] == payload["cases"][5]["main_range"]]
    assert len(same_range) == 3
    decisions = {case["case_id"]: "D" for case in payload["cases"]}
    decisions[payload["cases"][same_range[0]]["case_id"]] = "A"
    decisions[payload["cases"][same_range[1]]["case_id"]] = "B"
    doc = _document(payload, decisions)
    result = evaluator.evaluate_annotation_document(
        doc, payload=payload, lifecycle_report=_lifecycle(payload), strict_hash=False
    )

    assert result["status"] == "insufficient"
    assert result["recommendation"] == "insufficient"
    conflict_group = next(group for group in result["groups"] if len(group["case_ids"]) == 3)
    assert conflict_group["status"] == "conflict"
    assert result["metrics"]["observed_precision"] is None
    assert result["metrics"]["false_negatives"] is None


def test_c_target_equal_to_current_or_candidate_is_rejected() -> None:
    payload = _payload()
    doc = _document(payload)
    annotation = _c_annotation(payload)
    annotation["derived_split_ranges"] = deepcopy(payload["cases"][0]["current_partition"]["ranges"])
    annotation["split_after_segment_indices"] = [
        payload["cases"][0]["current_partition"]["ranges"][0][1],
        payload["cases"][0]["current_partition"]["ranges"][1][1],
    ]
    doc["cases"][0] = annotation
    doc["progress"] = {
        "total_cases": len(doc["cases"]),
        "reviewed_cases": 1,
        "unreviewed_cases": len(doc["cases"]) - 1,
        "complete": False,
    }
    generator.validate_annotation_document(doc, payload)

    result = evaluator.evaluate_annotation_document(
        doc, payload=payload, lifecycle_report=_lifecycle(payload), strict_hash=False
    )

    assert result["status"] == "insufficient"
    assert result["recommendation"] == "insufficient"
    assert any("target_equals_current_or_candidate" in item["reason"] for item in result["invalid_annotations"])


def test_lifecycle_counts_use_causal_predicates_not_source_complete_at() -> None:
    report = _lifecycle()
    checked = evaluator.validate_lifecycle_report(report, strict_hash=False)
    assert checked["valid"] is True
    assert checked["neutral_queue"] == {"total": 9, "causal_final": 8, "not_final": 1, "unavailable": 0}
    assert checked["gate15"] == {"total": 15, "causal_final": 13, "not_final": 2, "unavailable": 0}

    mutated = deepcopy(report)
    for row in mutated["lifecycle_certificates"]:
        for lane in ("force_full", "incremental"):
            if row.get(lane, {}).get("source_complete_at") is not None:
                row[lane]["source_complete_at"] = 1
    changed = evaluator.validate_lifecycle_report(mutated, strict_hash=False)
    assert changed["valid"] is True
    assert changed["neutral_queue"] == checked["neutral_queue"]
    assert changed["gate15"] == checked["gate15"]


def test_unconfirmed_annotations_are_unknown_and_do_not_promote() -> None:
    payload = _payload()
    decisions = {case["case_id"]: "A" for case in payload["cases"]}
    doc = _document(payload, decisions, confirmed=set())
    result = evaluator.evaluate_annotation_document(
        doc, payload=payload, lifecycle_report=_lifecycle(payload), strict_hash=False
    )

    assert result["candidate_observations"] == {"positive": 0, "false_positive": 0, "unknown": 9}
    assert result["metrics"]["observed_precision"] is None
    assert result["recommendation"] == "insufficient"
    assert result["production_eligible"] is False


def test_strict_lifecycle_hash_requires_verified_bytes_or_path() -> None:
    checked = evaluator.validate_lifecycle_report(_lifecycle(), strict_hash=True)
    assert checked["valid"] is False
    assert "lifecycle_report_hash_unverified" in checked["reasons"]


def test_lifecycle_hash_is_bound_to_the_same_parsed_bytes(tmp_path, monkeypatch) -> None:
    report = _lifecycle()
    raw = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    report_path = tmp_path / "lifecycle.json"
    report_path.write_bytes(raw)
    digest = evaluator._sha256_bytes(raw)
    monkeypatch.setattr(evaluator, "FROZEN_LIFECYCLE_REPORT_SHA256", digest)

    parsed = json.loads(raw.decode("utf-8"))
    assert evaluator.validate_lifecycle_report(parsed, report_path=report_path)["valid"] is True
    different_object = deepcopy(parsed)
    different_object["runner"]["symbol"] = "OTHER"
    rejected = evaluator.validate_lifecycle_report(different_object, report_path=report_path)
    assert rejected["valid"] is False
    assert "lifecycle_report_content_mismatch" in rejected["reasons"]


@pytest.mark.parametrize(
    ("status", "recommendation", "expected_code"),
    [("available", "promote", 0), ("available", "refine", 0), ("insufficient", "insufficient", 1), ("unavailable", "insufficient", 2)],
)
def test_cli_exit_code_contract(monkeypatch, tmp_path, status, recommendation, expected_code) -> None:
    result = {
        "schema_version": evaluator.SCHEMA_VERSION,
        "status": status,
        "recommendation": recommendation,
        "observed_precision": None,
        "lifecycle_counts": {},
    }
    monkeypatch.setattr(evaluator, "run", lambda **kwargs: result)
    assert evaluator.main(["--json-out", str(tmp_path / f"{status}.json")]) == expected_code


def _lifecycle(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Small semantic fixture; no test depends on the large real artifact."""
    neutral_by_id = {
        case["case_id"]: case for case in (payload or {}).get("cases", [])
    }
    neutral_ids = set(generator.EXPECTED_CANDIDATE_IDS)
    certificates = []
    for index, candidate_id in enumerate(generator.MECHANICAL_GATE_IDS):
        case = neutral_by_id.get(candidate_id)
        outer = case["outer_ranges"][1] if case else [9000 + index * 2, 9001 + index * 2]
        final = candidate_id not in {"w1140:5-3-9", "w1141:3-9-7"}
        lane = {
            "outer_range": list(outer),
            "exact_outer_materialized": True,
            "outer_dynamic": False,
            "direct_suffix_pending": False,
            "formal_confirmed": True,
            "dependency_root_start": 1,
            "outside_live_dependency": final,
            "causal_finality_status": "causal_final" if final else "not_final",
        }
        certificates.append(
            {
                "candidate_id": candidate_id,
                "following_outer_range": list(outer),
                "incremental": lane,
                "force_full": dict(lane),
            }
        )
    return {
        "schema_version": evaluator.FROZEN_LIFECYCLE_SCHEMA,
        "diagnostic_rule_version": evaluator.FROZEN_LIFECYCLE_RULE_VERSION,
        "status": "failed",
        "production_eligible": False,
        "runner": {
            "symbol": "XAUUSD",
            "base_level": "1M",
            "root_as_of": 5020,
            "manual_input": False,
            "manual_loaded": False,
            "production_partition_modified": False,
            "calls_are_isolated": True,
        },
        "calls": {"total": 8, "force_full": 5, "incremental": 3},
        "baseline": {
            "candidate_count": 1106,
            "role_rescue_count": 235,
            "mechanical_gate_count": 15,
            "semantic_fact_manifest_sha256": evaluator.FROZEN_SEMANTIC_FACT_MANIFEST_SHA256,
        },
        "source_failure_manifest": {
            "valid": True,
            "canonical_sha256": evaluator.FROZEN_SOURCE_FAILURE_MANIFEST_SHA256,
        },
        "lifecycle_certificates": certificates,
    }
