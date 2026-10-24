"""Focused contract tests for the companion role-gate diagnostic.

The diagnostic is deliberately post-hoc.  These tests exercise its frozen
input, feature/label separation, chronology, and train-only rule selection
contracts without invoking the production partitioner.
"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

import pytest

import scripts.audit.analyze_l0_three_walk_role_gate as role_gate


def _candidate(
    candidate_id: str,
    *,
    observation_range: tuple[int, int] = (1, 10),
    split: str | None = None,
    accepted: bool = True,
    role_rescued: bool = False,
    boundary_signature: str = "b0",
) -> dict[str, Any]:
    start, end = observation_range
    row: dict[str, Any] = {
        "candidate_id": candidate_id,
        "window_id": candidate_id.split(":", 1)[0],
        "window_range": [start + 1, end - 1],
        "observation_range": [start, end],
        "feature_available_at": end,
        "current_partition": {"lengths": [3, 3, 3], "ranges": [[start + 1, start + 3], [start + 4, start + 6], [start + 7, end - 1]]},
        "candidate_partition": {"lengths": [3, 3, 3], "ranges": {"left": [start + 1, start + 3], "middle": [start + 4, start + 6], "right": [start + 7, end - 1]}},
        "boundary_move_vector": [0, 0],
        "boundary_move_max": 0,
        "accepted": accepted,
        "role_rescue": {
            "eligible": role_rescued,
            "rescued_block": "middle" if role_rescued else None,
            "rescued_block_position": 1 if role_rescued else None,
        },
        "features": {
            "role_rescued": role_rescued,
            "favorable_move_delta_positive": role_rescued,
            "strict_endpoint_delta_nonnegative": True,
            "pivot_delta_nonnegative": True,
            "boundary_move_max_le_2": True,
            "window_class": "small",
            "boundary_edit_signature": boundary_signature,
        },
    }
    if split is not None:
        row["features"]["chronology_split"] = split
    return row


def _frozen(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema_version": "l0_three_walk_rephase_audit_v1",
        "candidate_count": len(candidates),
        "candidates": deepcopy(candidates),
        "candidate_summary_hash": "placeholder",
        "runner": {
            "mode": "force_full_recompute",
            "previous_state_used": False,
            "classified_input_row_count": 5020,
            "as_of_root_idx": 5020,
            "domain": [3328, 5020],
            "manual_loaded_after_production_call": True,
            "manual_json_passed_to_production": False,
        },
    }
    report["candidate_summary_hash"] = role_gate._rephase_candidate_summary_hash(candidates)
    return report


def test_frozen_source_and_hash_are_required() -> None:
    candidate = _candidate("w1:3-3-3")
    report = _frozen([candidate])
    checked = role_gate.validate_frozen_inputs(report, expected_candidate_count=1)
    assert checked["valid"] is True
    assert checked["source_hash_checked"] is False
    assert checked["checks"]["source_hash"] is False
    report["candidate_summary_hash"] = "bad"
    invalid = role_gate.validate_frozen_inputs(report, expected_candidate_count=1)
    assert invalid["valid"] is False
    assert "candidate_summary_hash_mismatch" in invalid["reasons"]


def test_feature_manifest_is_independent_of_labels() -> None:
    candidate = _candidate("w1:3-3-3")
    features = role_gate.build_candidate_features([candidate])
    before = role_gate.feature_manifest_hash(features)
    labelled = deepcopy(candidate)
    labelled["labels"] = {"partition_truth": {"value": True}}
    labelled["manual_label"] = False
    after = role_gate.feature_manifest_hash(role_gate.build_candidate_features([labelled]))
    assert before == after


def test_chronology_uses_outer_observation_and_following_availability() -> None:
    assert role_gate.chronology_split([1, 20], feature_available_at=20) == "train"
    assert role_gate.chronology_split([4529, 4540], feature_available_at=4540) == "holdout"
    assert role_gate.chronology_split([4520, 4530], feature_available_at=4530) == "embargo"


def test_labels_remain_separate() -> None:
    candidate = _candidate("w880:7-3-3", role_rescued=True)
    labelled = role_gate.attach_labels(
        [candidate],
        manual_gold={"segments": []},
        dispute_annotations={"cases": [{"case_id": candidate["candidate_id"], "disputed_range": [candidate["candidate_partition"]["ranges"]["middle"][0], candidate["candidate_partition"]["ranges"]["middle"][1]], "decision": "A"}]},
        conflict_review={"cases": [{"case_id": "c1", "range": candidate["candidate_partition"]["ranges"]["middle"], "choice": "C"}]},
    )[0]
    assert set(labelled["labels"]) == {"partition_truth", "dispute_block_a", "conflict_block_choice"}
    assert labelled["labels"]["dispute_block_a"]["value"] is True
    assert labelled["labels"]["conflict_block_choice"]["choices"] == ["C"]


def test_rule_whitelist_is_fixed_and_at_most_two_predicates() -> None:
    assert len(role_gate.RULE_WHITELIST) == 3
    for rule in role_gate.RULE_WHITELIST:
        assert len(rule["predicates"]) <= 2
        assert all(predicate.get("operator") == "eq" for predicate in rule["predicates"])
        assert all("threshold_source" not in predicate for predicate in rule["predicates"])


def test_holdout_label_flip_does_not_change_frozen_rule_hash() -> None:
    candidates = [
        _candidate("train:1", observation_range=(1, 20), role_rescued=True),
        _candidate("train:2", observation_range=(21, 40), role_rescued=False),
        _candidate("holdout:1", observation_range=(4529, 4540), role_rescued=True),
    ]
    labels = {"train:1": True, "train:2": False, "holdout:1": False}
    first = role_gate.evaluate_rule_whitelist(candidates, labels=labels)
    labels["holdout:1"] = True
    second = role_gate.evaluate_rule_whitelist(candidates, labels=labels)
    assert first["selection"]["rule_hash"] == second["selection"]["rule_hash"]
    assert second["selection"]["holdout_used_for_selection"] is False


def test_production_eligibility_requires_exact_six_positive_zero_errors() -> None:
    candidates = [_candidate(f"c{i}", role_rescued=(i < 6)) for i in range(8)]
    labels = {f"c{i}": i < 6 for i in range(8)}
    evaluated = role_gate.evaluate_rule_whitelist(candidates, labels=labels)
    assert evaluated["production_eligible"] is True
    assert evaluated["eligibility"]["required_true_positive"] == 6
    assert evaluated["eligibility"]["overall_zero_error"] is True


def test_review_queue_is_train_only_and_deduplicated() -> None:
    candidates = [
        _candidate("a", observation_range=(1, 20), boundary_signature="same"),
        _candidate("b", observation_range=(21, 40), boundary_signature="same"),
        _candidate("c", observation_range=(4529, 4540), boundary_signature="holdout"),
    ]
    result = role_gate.evaluate_rule_whitelist(candidates, labels={"a": False, "b": False, "c": False})
    assert all(item["split"] == "train" for item in result["review_queue"])
    assert len({item["boundary_edit_signature"] for item in result["review_queue"]}) == len(result["review_queue"])


def test_indistinguishable_feature_signature_conflict_is_reported() -> None:
    first = _candidate("a", role_rescued=True)
    second = deepcopy(first)
    second["candidate_id"] = "b"
    result = role_gate.evaluate_rule_whitelist([first, second], labels={"a": True, "b": False})
    assert result["indistinguishable_label_conflicts"]


def test_frozen_report_has_expected_overall_candidate_count() -> None:
    path = Path(__file__).resolve().parents[2] / "output" / "l0_l1_review_current_rules" / "xauusd_l0_three_walk_rephase_asof5020_20260831.json"
    if not path.exists():
        pytest.skip("frozen rephase report is not present")
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    checked = role_gate.validate_frozen_inputs(
        report,
        source_hash=role_gate.ROOT_PREFIX_CANONICAL_SHA256,
    )
    assert checked["valid"] is True
    assert checked["candidate_count"] == 1106
    assert checked["computed_candidate_summary_hash"] == role_gate.CANDIDATE_SUMMARY_SHA256
    assert checked["declared_candidate_summary_hash"] == role_gate.CANDIDATE_SUMMARY_SHA256
    assert checked["checks"]["candidate_summary_hash_registered"] is True
    assert checked["window_mechanical_manifest"]["count"] == role_gate.EXPECTED_WINDOW_COUNT
    assert checked["window_mechanical_manifest"]["sha256"] == role_gate.WINDOW_MECHANICAL_MANIFEST_SHA256


def test_dispute_is_bound_to_exact_candidate_id_not_shared_range() -> None:
    first = _candidate("w880:7-3-3", role_rescued=True)
    second = deepcopy(first)
    second["candidate_id"] = "w-other:7-3-3"
    target = first["candidate_partition"]["ranges"]["middle"]
    labelled = role_gate.attach_labels(
        [first, second],
        manual_gold={"segments": []},
        dispute_annotations={
            "cases": [{"case_id": first["candidate_id"], "disputed_red_range": target, "decision": "A"}]
        },
    )
    assert labelled[0]["labels"]["dispute_block_a"]["available"] is True
    assert labelled[1]["labels"]["dispute_block_a"]["available"] is False


def test_pareto_uses_all_train_feature_rows_independent_of_labels() -> None:
    candidates = [
        _candidate("train:a", observation_range=(1, 20), role_rescued=True),
        _candidate("train:b", observation_range=(21, 40), role_rescued=False),
        _candidate("holdout:a", observation_range=(4529, 4540), role_rescued=True),
    ]
    first = role_gate.evaluate_rule_whitelist(candidates, labels={"train:a": True})
    flipped = role_gate.evaluate_rule_whitelist(candidates, labels={"train:a": False, "train:b": True})
    assert first["pareto"] == flipped["pareto"]
    assert first["pareto"]["label_free"] is True


def _real_frozen_and_root() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    frozen_path = role_gate.DEFAULT_FROZEN_REPHASE
    root_path = role_gate.DEFAULT_ROOT_L0
    if not frozen_path.exists() or not root_path.exists():
        pytest.skip("frozen rephase or root L0 source is not present")
    frozen = json.loads(frozen_path.read_text(encoding="utf-8-sig"))
    root, _ = role_gate._load_root_l0(root_path)
    return frozen, root


def test_real_rebuild_contract_is_1106_to_235_and_gate_is_not_production_eligible() -> None:
    frozen, root = _real_frozen_and_root()
    report = role_gate.build_role_gate_report(
        frozen,
        root[: role_gate.EXPECTED_AS_OF],
        manual_gold=json.loads(role_gate.DEFAULT_MANUAL_GOLD.read_text(encoding="utf-8-sig")),
        dispute_annotations=json.loads(role_gate.DEFAULT_DISPUTE.read_text(encoding="utf-8-sig")),
        conflict_review=json.loads(role_gate.DEFAULT_CONFLICT.read_text(encoding="utf-8-sig")),
    )
    observed = report["counts"]["observed"]
    assert observed["candidate_count"] == 1106
    assert observed["role_rescue_count"] == 235
    assert observed["partition_labelled_count"] == 83
    assert observed["positive_count"] == 6
    assert observed["negative_count"] == 77
    assert report["status"] == "available"
    assert report["production_eligible"] is False
    assert report["candidate_summary_hash"] == role_gate.CANDIDATE_SUMMARY_SHA256
    assert report["registered_candidate_summary_hash"] == role_gate.CANDIDATE_SUMMARY_SHA256
    assert report["candidate_id_manifest"]["count"] == 1106
    assert report["candidate_id_manifest"]["sha256"] == role_gate.CANDIDATE_ID_MANIFEST_SHA256
    assert report["window_mechanical_manifest"]["count"] == role_gate.EXPECTED_WINDOW_COUNT
    assert report["window_mechanical_manifest"]["sha256"] == role_gate.WINDOW_MECHANICAL_MANIFEST_SHA256
    assert report["role_rescue_id_manifest"]["count"] == 235
    assert report["role_rescue_id_manifest"]["sha256"] == role_gate.ROLE_RESCUE_ID_MANIFEST_SHA256
    assert report["approved_partition_id_manifest"]["count"] == 83
    assert report["approved_partition_id_manifest"]["sha256"] == role_gate.APPROVED_PARTITION_ID_MANIFEST_SHA256
    assert report["gate_truth"]["candidate_id_manifest"]["sha256"] == role_gate.APPROVED_PARTITION_ID_MANIFEST_SHA256
    assert report["best_gate_metrics"]["rule_id"] == "role_rescue_and_move"
    assert report["best_gate_metrics"]["true_positive"] == 5
    assert report["best_gate_metrics"]["false_positive"] == 0
    assert report["best_gate_metrics"]["false_negative"] == 1
    assert report["best_gate_metrics"]["missing_positive_candidate_ids"] == ["w1004:7-3-5"]
    assert report["temporal_safety"]["future_data_used_for_candidate_generation"] == "not_verified"
    assert report["temporal_safety"]["raw_feature_rows_bounded_to_observation"] is True
    assert report["temporal_safety"]["repainting"] == "not_verified"
    assert report["temporal_safety"]["incremental_full_recompute_parity"] == "not_verified"


def test_real_role_rescue_gate_fields_are_not_unavailable() -> None:
    frozen, root = _real_frozen_and_root()
    candidates = role_gate.rebuild_role_gate_candidates(
        frozen,
        root[: role_gate.EXPECTED_AS_OF],
        strict_source=True,
    )
    rescued = [row for row in candidates if row.get("role_rescue", {}).get("eligible")]
    assert rescued
    for row in rescued:
        gates = row["recomputed_gates"]
        assert gates["status"] == "pass"
        assert all(value == "pass" for value in gates["gate_statuses"].values())


def test_root_price_tamper_and_candidate_tail_are_unavailable() -> None:
    frozen, root = _real_frozen_and_root()
    prefix = deepcopy(root[: role_gate.EXPECTED_AS_OF])
    assert role_gate.validate_root_prefix(prefix)["valid"] is True
    prefix[100]["p1"] = float(prefix[100]["p1"]) + 0.01
    assert role_gate.validate_root_prefix(prefix)["valid"] is False
    tail = deepcopy(frozen)
    tail["candidates"][0]["window_range"][1] = role_gate.EXPECTED_AS_OF + 1
    checked = role_gate.validate_candidate_ranges(tail)
    assert checked["valid"] is False
    assert any("out_of_prefix" in reason for reason in checked["reasons"])


def test_candidate_membership_manifest_rejects_replacement() -> None:
    frozen, _ = _real_frozen_and_root()
    checked = role_gate.validate_frozen_inputs(frozen, source_hash=role_gate.ROOT_PREFIX_CANONICAL_SHA256)
    assert checked["valid"] is True
    assert checked["candidate_id_manifest"]["sha256"] == role_gate.CANDIDATE_ID_MANIFEST_SHA256
    tampered = deepcopy(frozen)
    tampered["candidates"][0]["candidate_id"] = "w9999:3-3-3"
    tampered_checked = role_gate.validate_frozen_inputs(
        tampered,
        source_hash=role_gate.ROOT_PREFIX_CANONICAL_SHA256,
    )
    assert tampered_checked["valid"] is False
    assert "candidate_id_manifest_mismatch" in tampered_checked["reasons"]


def test_resigned_candidate_mechanical_payload_is_rejected() -> None:
    frozen, _ = _real_frozen_and_root()
    tampered = deepcopy(frozen)
    partition = tampered["candidates"][0]["candidate_partition"]
    partition["ranges"]["middle"] = [3375, 3379]
    partition["ranges"]["right"] = [3380, 3382]
    partition["lengths"] = [3, 5, 3]
    partition["boundaries"] = [3374, 3379]
    tampered["candidate_summary_hash"] = role_gate._rephase_candidate_summary_hash(tampered["candidates"])
    assert role_gate.validate_candidate_ranges(tampered)["valid"] is True
    checked = role_gate.validate_frozen_inputs(
        tampered,
        source_hash=role_gate.ROOT_PREFIX_CANONICAL_SHA256,
    )
    assert checked["valid"] is False
    assert "candidate_summary_hash_not_registered" in checked["reasons"]


def test_window_guard_status_tamper_is_rejected_by_fixed_manifest() -> None:
    frozen, _ = _real_frozen_and_root()
    tampered = deepcopy(frozen)
    window = tampered["windows"][0]
    window["status"] = "available" if window["status"] != "available" else "unavailable"
    checked = role_gate.validate_frozen_inputs(
        tampered,
        source_hash=role_gate.ROOT_PREFIX_CANONICAL_SHA256,
    )
    assert checked["valid"] is False
    assert "window_mechanical_manifest_mismatch" in checked["reasons"]
    assert checked["window_mechanical_manifest"]["sha256"] != role_gate.WINDOW_MECHANICAL_MANIFEST_SHA256
