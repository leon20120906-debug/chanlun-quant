"""Focused contract tests for the labels-free prefix replay companion."""

from __future__ import annotations

import copy
import inspect
from typing import Any

import pytest

from scripts.audit import analyze_l0_three_walk_prefix_replay as replay


def _block(bounds: list[int], *, movement: float, endpoint: int) -> dict[str, Any]:
    return {
        "range": list(bounds),
        "movement": movement,
        "strict_endpoint_extreme_score": endpoint,
        "formal_confirmation_status": "pass",
    }


def _candidate(number: int, availability: int) -> dict[str, Any]:
    window_start = 3 + number
    window_end = window_start + 14
    current = [
        [window_start, window_start + 4],
        [window_start + 5, window_start + 9],
        [window_start + 10, window_end],
    ]
    proposed = [
        [window_start, window_start + 4],
        [window_start + 5, window_start + 7],
        [window_start + 8, window_end],
    ]
    candidate_id = f"w{number}:5-3-7"
    return {
        "candidate_id": candidate_id,
        "window_id": f"w{number}",
        "window_position": number,
        "window_range": [window_start, window_end],
        "outer_ranges": [[window_start - 2, window_start - 1], [window_end + 1, availability]],
        "current_partition": {
            "ranges": current,
            "lengths": [5, 5, 5],
        },
        "candidate_partition": {
            "ranges": {"left": proposed[0], "middle": proposed[1], "right": proposed[2]},
            "lengths": [5, 3, 7],
        },
        "role_rescue": {"eligible": True, "rescued_block": "middle", "rescued_block_position": 1},
        "role_blocks": [{"centers": []}, {"centers": [{"member_count": 3}]}, {"centers": []}],
        "window_status": "available",
        "window_guard": {},
        "features": {
            "role_facts": {"role_rescued": True},
            "production_gates": {"status": "pass", "all_required_gates_pass": True},
            "partition": {"candidate_lengths": [5, 3, 7]},
        },
        "recomputed_gates": {
            "status": "pass",
            "gate_statuses": {"legal": "pass", "structure": "pass", "confirmation": "pass"},
            "current_blocks": [
                _block(current[0], movement=1.0, endpoint=1),
                _block(current[1], movement=1.0, endpoint=1),
                _block(current[2], movement=1.0, endpoint=1),
            ],
            "candidate_blocks": [
                _block(proposed[0], movement=1.5, endpoint=2),
                _block(proposed[1], movement=1.0, endpoint=1),
                _block(proposed[2], movement=1.5, endpoint=2),
            ],
        },
    }


def _root_rows(count: int = 30) -> list[dict[str, Any]]:
    return [{"idx": index, "p1": float(index), "p2": float(index + 1)} for index in range(1, count + 1)]


def _synthetic_replay(*, fallback: bool = False, signature_drift: bool = False, bad_force: bool = False):
    frozen_candidates = [_candidate(1, 19), _candidate(2, 20)]
    frozen = {"candidates": copy.deepcopy(frozen_candidates), "windows": []}
    calls: list[dict[str, Any]] = []

    def classifier(rows, *, previous_state, force_full, **kwargs):
        calls.append({"count": len(rows), "force_full": force_full, "previous_state": previous_state})
        if force_full:
            mode = "full_recompute" if bad_force else "forced_full_recompute"
        else:
            mode = "fallback_full" if fallback else "incremental"
        report = {"levels": [{"level": "L0", "payload": {"final_units": [{"start": 1, "end": len(rows)}]}}]}
        if signature_drift and not force_full:
            report["levels"][0]["payload"]["final_units"][0]["direction"] = "down"
        return {
            "report": report,
            "update_mode": mode,
            "requires_full_audit": mode != "incremental",
            "next_state": {"input_revision": f"r{len(rows)}", "count": len(rows)},
        }

    manual_seen: list[Any] = []

    def analysis_adapter(report, *, expected_input_count):
        return ({"units": [], "l0": []}, {})

    def rephase_auditor(units, l0, *, manual_payload, domain_start, domain_end, **kwargs):
        manual_seen.append(manual_payload)
        return {
            "candidates": [copy.deepcopy(row) for row in frozen_candidates if replay._availability(row) <= domain_end],
            "windows": [],
        }

    def role_rebuilder(report, rows, **kwargs):
        return report.get("candidates", frozen_candidates)

    def state_validator(state, rows, **kwargs):
        return {"valid": True, "append_only": int(state.get("count", 0)) < len(rows)}

    def input_revision(rows):
        return f"r{len(rows)}"

    result = replay.audit_prefix_replay(
        frozen,
        _root_rows(),
        prefixes=(19, 20),
        seed_prefix=18,
        classifier=classifier,
        analysis_adapter=analysis_adapter,
        rephase_auditor=rephase_auditor,
        role_rebuilder=role_rebuilder,
        state_validator=state_validator,
        input_revision=input_revision,
        algorithm_revision="synthetic-revision",
        validate_inputs=False,
        strict_manifests=False,
    )
    return result, calls, manual_seen


def test_fixed_manifests_are_canonical_and_no_manual_argument_is_exposed():
    assert replay.candidate_id_manifest(replay.EXPECTED_GATE_IDS)["sha256"] == replay.PREFIX_GATE_ID_MANIFEST_SHA256
    groups = [
        {"feature_available_at": 3754, "candidate_ids": ["w880:7-3-3"]},
        {"feature_available_at": 4882, "candidate_ids": ["w1136:5-9-3", "w1136:5-3-9", "w1136:5-5-7"]},
    ]
    manifest = replay.prefix_group_manifest(groups)
    assert manifest["groups"][1]["candidate_ids"] == ["w1136:5-3-9", "w1136:5-5-7", "w1136:5-9-3"]
    assert manifest["sha256"] != replay.PREFIX_GROUP_MANIFEST_SHA256  # partial schedule is not the frozen 13-group manifest
    assert "manual_path" not in inspect.signature(replay.run).parameters


def test_baseline_manifests_reject_same_count_member_or_fact_changes():
    rows = [_candidate(1, 19), _candidate(2, 20)]
    good = replay.baseline_mechanical_manifests(rows)
    assert replay.validate_baseline_manifests(good, strict=False)["valid"] is True

    swapped = copy.deepcopy(good)
    swapped["role_rescue_id_manifest"] = {
        **swapped["role_rescue_id_manifest"],
        "ordered_candidate_ids": ["w2:5-3-7", "w1:5-3-7"],
    }
    assert replay.validate_baseline_manifests(swapped, strict=False)["valid"] is False

    fact_tampered = copy.deepcopy(good)
    fact_tampered["semantic_fact_manifest"]["rows"][0]["facts"]["window_status"] = "tampered"
    assert replay.validate_baseline_manifests(fact_tampered, strict=False)["valid"] is False


def test_force_full_markers_are_required_for_seed_and_references():
    result, _, _ = _synthetic_replay(bad_force=True)
    assert result["status"] == "failed"
    assert "force_full_not_exercised" in result["failure_categories"]


def test_synthetic_spy_uses_seed_plus_force_and_incremental_chain_without_labels():
    result, calls, manual_seen = _synthetic_replay()
    assert result["status"] == "available"
    assert result["production_eligible"] is False
    assert result["replay_calls"] == {
        "force_full": 3,
        "incremental": 2,
        "expected_force_full": 3,
        "expected_incremental": 2,
    }
    assert [item["count"] for item in calls] == [18, 19, 19, 20, 20]
    assert [item["force_full"] for item in calls] == [True, True, False, True, False]
    assert calls[2]["previous_state"]["count"] == 18
    assert calls[4]["previous_state"]["count"] == 19
    assert manual_seen == [None, None]
    assert result["temporal_safety"]["upstream_kline_to_l0_causality"] == "not_verified"
    assert result["temporal_safety"]["historical_terminal_lifecycle_reconstruction"] == "not_verified"
    assert result["temporal_safety"]["predecessor_incremental_state_chain_integrity"] == "verified_conditional_on_frozen_root"


def test_fallback_full_and_signature_mismatch_fail_closed():
    fallback, _, _ = _synthetic_replay(fallback=True)
    assert fallback["status"] == "failed"
    assert "incremental_not_exercised" in fallback["failure_categories"]

    mismatch, _, _ = _synthetic_replay(signature_drift=True)
    assert mismatch["status"] == "failed"
    assert "incremental_full_signature_mismatch" in mismatch["failure_categories"]


def test_semantic_key_ignores_ordinal_but_fact_drift_is_a_failure():
    original = _candidate(1, 19)
    renamed = copy.deepcopy(original)
    renamed["candidate_id"] = "w999:5-3-7"
    renamed["window_id"] = "w999"
    renamed["window_position"] = 99
    failures, structural_equal = replay._compare_candidate(
        original,
        renamed,
        gate=lambda row: True,
    )
    assert structural_equal is True
    assert failures == ["ordinal_only_drift"]

    drifted = copy.deepcopy(original)
    drifted["current_partition"]["ranges"][0] = [3, 9]
    failures, structural_equal = replay._compare_candidate(
        original,
        drifted,
        gate=lambda row: True,
    )
    assert structural_equal is False
    assert "current_partition_drift" in failures


def test_public_signature_excludes_timing_dependency_state_but_not_decisions():
    base = {
        "report": {
            "levels": [{"level": "L0", "payload": {"final_units": [{"direction": "up"}]}}],
            "generated_at": "a",
            "dependency": {"root_start": 1},
        },
        "diagnostics": {"timings_ms": {"L0": 1}},
        "next_state": {"revision": "a"},
    }
    same = copy.deepcopy(base)
    same["report"]["generated_at"] = "b"
    same["diagnostics"]["timings_ms"]["L0"] = 999
    same["next_state"]["revision"] = "b"
    assert replay.public_decision_signature(base) == replay.public_decision_signature(same)
    changed = copy.deepcopy(base)
    changed["report"]["levels"][0]["payload"]["final_units"][0]["direction"] = "down"
    assert replay.public_decision_signature(base) != replay.public_decision_signature(changed)


def test_invalid_schedule_fails_before_classifier_calls():
    result = replay.audit_prefix_replay(
        {"candidates": [], "windows": []},
        _root_rows(),
        prefixes=(20, 19),
        seed_prefix=18,
        validate_inputs=False,
        strict_manifests=False,
        classifier=lambda *args, **kwargs: pytest.fail("classifier must not be called"),
    )
    assert result["status"] == "failed"
    assert "prefix_schedule_invalid" in result["failure_categories"]
