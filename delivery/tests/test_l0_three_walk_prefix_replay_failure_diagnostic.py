"""Focused tests for the isolated prefix-replay failure diagnostic."""

from __future__ import annotations

import copy
from typing import Any

from scripts.audit import analyze_l0_three_walk_prefix_replay_failures as diagnostic


def _unit(bounds: list[int], *, direction: str = "up", dynamic: bool = False) -> dict[str, Any]:
    return {
        "root_range": list(bounds),
        "unit_type": "walk",
        "direction": direction,
        "segment_count": bounds[1] - bounds[0] + 1,
        "segment_indices": list(range(bounds[0], bounds[1] + 1)),
        "p1": float(bounds[0]),
        "p2": float(bounds[1]),
        "dynamic": dynamic,
        "is_sure": True,
        "direct_suffix_pending": False,
    }


def _outcome(*, direction: str = "up", formal_direction: str = "up", dependency_start: int = 20, dynamic: bool = False):
    report = {
        "levels": [
            {
                "level": "L0",
                "payload": {
                    "final_units": [_unit([4, 6], direction=direction, dynamic=dynamic)],
                    "next_segments": [{"root_range": [4, 6], "direction": formal_direction, "confirmed": True, "direct_suffix_pending": False, "source_root_l0_segment_indices": [4, 5, 6], "p1": 1.0, "p2": 2.0, "high": 3.0, "low": 0.0}],
                    "formal_next_segments": [{"root_range": [4, 6], "direction": formal_direction, "confirmed": True, "direct_suffix_pending": False, "source_root_l0_segment_indices": [4, 5, 6], "p1": 1.0, "p2": 2.0, "high": 3.0, "low": 0.0}],
                },
                "validation": {"valid": True},
            }
        ],
        "diagnostics": {"stable": True},
    }
    return {
        "report": report,
        "update_mode": "forced_full_recompute",
        "requires_full_audit": True,
        "next_state": {
            "dependency": {"root_start": dependency_start},
            "levels": {"L0": {"final_units": [_unit([4, 6], direction=direction, dynamic=dynamic)]}},
        },
    }


def _candidate() -> dict[str, Any]:
    return {
        "candidate_id": "w1:5-3-7",
        "window_id": "w1",
        "window_position": 1,
        "window_range": [1, 15],
        "outer_ranges": [[1, 1], [16, 20]],
        "feature_available_at": 20,
        "current_partition": {"ranges": [[1, 5], [6, 10], [11, 15]]},
        "candidate_partition": {"ranges": {"left": [1, 5], "middle": [6, 8], "right": [9, 15]}},
        "window_guard": {},
        "window_status": "available",
        "role_rescue": {"eligible": True},
        "role_blocks": [{"centers": []}, {"centers": [{"member_count": 3}]}, {"centers": []}],
        "recomputed_gates": {"status": "pass"},
    }


def test_projection_three_lanes_and_first_diff():
    full = _outcome()
    incremental = copy.deepcopy(full)
    incremental["report"]["diagnostics"]["stable"] = False
    delivery_diff = diagnostic.first_structural_diff(full, incremental)
    assert delivery_diff["equal"] is False
    assert delivery_diff["lane"] == "delivery_metadata"
    assert diagnostic.classify_failure(full, incremental) == "signature_false_positive"

    incremental = copy.deepcopy(full)
    incremental["report"]["levels"][0]["payload"]["final_units"][0]["direction"] = "down"
    partition_diff = diagnostic.first_structural_diff(full, incremental)
    assert partition_diff["lane"] == "partition"
    assert partition_diff["level"] == "L0"
    assert partition_diff["range"] == [4, 6]
    assert diagnostic.classify_failure(full, incremental) == "partition_drift"

    incremental = copy.deepcopy(full)
    incremental["report"]["levels"][0]["payload"]["formal_next_segments"][0]["direction"] = "down"
    formal_diff = diagnostic.first_structural_diff(full, incremental)
    assert formal_diff["lane"] == "formal_projection"
    assert formal_diff["level"] == "L0"
    formal_row = diagnostic.canonical_decision_projection(full)["formal_projection"]["L0"]["formal_next_segments"][0]
    assert formal_row["source_root_l0_segment_indices"] == [4, 5, 6]
    assert formal_row["geometry"] == {"p1": 1.0, "p2": 2.0, "high": 3.0, "low": 0.0}
    assert diagnostic.classify_failure(full, incremental) == "projection_contract"


def test_timing_and_classifier_metadata_are_not_structural_decisions():
    full = _outcome()
    incremental = copy.deepcopy(full)

    full["report"]["timings_ms"] = {
        "classifier": 1.25,
        "elapsed_ms": 3.5,
        "generated_at": "2026-09-01T00:00:00Z",
    }
    incremental["report"]["timings_ms"] = {
        "classifier": 9.75,
        "elapsed_ms": 14.0,
        "generated_at": "2026-09-01T00:00:01Z",
    }
    full["report"]["levels"][0]["timings_ms"] = {
        "classifier": 2.0,
        "elapsed_ms": 4.0,
        "generated_at": "2026-09-01T00:00:00Z",
    }
    incremental["report"]["levels"][0]["timings_ms"] = {
        "classifier": 8.0,
        "elapsed_ms": 16.0,
        "generated_at": "2026-09-01T00:00:01Z",
    }
    full["classifier_elapsed_seconds"] = 0.25
    incremental["classifier_elapsed_seconds"] = 0.75

    assert diagnostic.canonical_decision_projection(full) == diagnostic.canonical_decision_projection(incremental)
    diff = diagnostic.first_structural_diff(full, incremental)
    assert diff["equal"] is True

    full["confirmation_timing_policy"] = "strict"
    incremental["confirmation_timing_policy"] = "lenient"
    diff = diagnostic.first_structural_diff(full, incremental)
    assert diff["equal"] is False
    assert diff["lane"] == "delivery_metadata"
    assert diff["path"] == "delivery_metadata.outcome.confirmation_timing_policy"


def test_lifecycle_dynamic_closure_finality_and_repaint():
    dynamic = diagnostic.following_outer_lifecycle(_outcome(dynamic=True), [4, 6])
    assert dynamic["exact_outer_materialized"] is True
    assert dynamic["outer_dynamic"] is True
    assert dynamic["causal_finality_status"] == "not_final"

    closure = diagnostic.following_outer_lifecycle(_outcome(dependency_start=5), [4, 6])
    assert closure["outside_live_dependency"] is False
    assert closure["causal_finality_status"] == "not_final"

    final = diagnostic.following_outer_lifecycle(_outcome(dependency_start=20), [4, 6])
    assert final["source_complete_at"] is None
    assert final["formal_confirmed"] is True
    assert final["outside_live_dependency"] is True
    assert final["causal_finality_status"] == "causal_final"
    later = copy.deepcopy(final)
    later["causal_finality_status"] = "not_final"
    later["outer_dynamic"] = True
    assert diagnostic.detect_post_finality_repaint([final, later]) is True

    missing = copy.deepcopy(_outcome())
    missing["next_state"]["levels"]["L0"]["final_units"][0].pop("dynamic")
    missing_lifecycle = diagnostic.following_outer_lifecycle(missing, [4, 6])
    assert missing_lifecycle["outer_dynamic"] is None
    assert missing_lifecycle["causal_finality_status"] == "unavailable"

    global_pending_only = copy.deepcopy(_outcome())
    for row in global_pending_only["report"]["levels"][0]["payload"]["next_segments"] + global_pending_only["report"]["levels"][0]["payload"]["formal_next_segments"]:
        row.pop("direct_suffix_pending", None)
    global_pending_only["report"]["levels"][0]["boundary_pending"] = [{"root_range": [1, 20]}]
    global_pending_lifecycle = diagnostic.following_outer_lifecycle(global_pending_only, [4, 6])
    assert global_pending_lifecycle["direct_suffix_pending"] is None
    assert global_pending_lifecycle["causal_finality_status"] == "unavailable"


def test_eight_calls_and_state_chain_and_both_candidate_lanes():
    rows = [{"idx": index, "p1": float(index), "p2": float(index + 1)} for index in range(1, 5001)]
    frozen_candidates = [_candidate()]
    frozen = {"candidates": copy.deepcopy(frozen_candidates), "windows": []}
    source = {"replays": [], "schema_version": "old"}
    calls: list[dict[str, Any]] = []
    rebuilt: list[dict[str, Any]] = []

    def classifier(rows, *, previous_state, force_full, **kwargs):
        calls.append({"prefix": len(rows), "force": force_full, "previous": previous_state})
        return {
            "report": _outcome()["report"],
            "update_mode": "forced_full_recompute" if force_full else "incremental",
            "requires_full_audit": bool(force_full),
            "next_state": {"input_revision": f"r{len(rows)}", "count": len(rows), "token": ("force" if force_full else "incremental"), "dependency": {"root_start": 10000}},
        }

    def analysis_adapter(report, *, expected_input_count):
        return {"units": [], "l0": []}, {"input": expected_input_count}

    def rephase_auditor(units, l0, *, manual_payload, **kwargs):
        assert manual_payload is None
        return {"candidates": copy.deepcopy(frozen_candidates), "windows": []}

    def role_rebuilder(report, rows, **kwargs):
        rebuilt.append({"manual": kwargs.get("manual_payload"), "prefix": len(rows)})
        return copy.deepcopy(report["candidates"])

    def state_validator(state, rows, **kwargs):
        return {"valid": True, "append_only": int(state.get("count", 0)) < len(rows)}

    result = diagnostic.audit_failure_replay(
        source,
        frozen,
        rows,
        classifier=classifier,
        analysis_adapter=analysis_adapter,
        rephase_auditor=rephase_auditor,
        role_rebuilder=role_rebuilder,
        state_validator=state_validator,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_manifests=False,
    )
    # The isolated projections are equal in this spy, but the same prefixes are
    # known mismatches in the original schedule; that is the diagnostic's
    # isolated-replay-not-reproduced classification.
    assert result["status"] == "failed"
    assert "isolated_replay_not_reproduced" in result["failure_categories"]
    assert result["production_eligible"] is False
    assert result["calls"] == {"total": 8, "force_full": 5, "incremental": 3, "expected_total": 8, "expected_force_full": 5, "expected_incremental": 3}
    assert [call["prefix"] for call in calls] == [4202, 4205, 4205, 4882, 4906, 4906, 4909, 4909]
    assert [call["force"] for call in calls] == [True, True, False, True, True, False, True, False]
    assert calls[2]["previous"]["count"] == 4202
    assert calls[5]["previous"]["count"] == 4882
    assert calls[7]["previous"]["count"] == 4906
    assert calls[2]["previous"]["token"] == "force"
    assert calls[7]["previous"]["token"] == "incremental"
    final_chain_record = next(row for row in result["chains"] if row["episode"] == "4909")
    assert final_chain_record["target_prefix"] == 4909
    assert final_chain_record["incremental"]["prefix"] == 4909
    assert final_chain_record["incremental"]["previous_state_source"] == "incremental:4906"
    assert len(rebuilt) == 8
    assert all(row["manual"] is None for row in rebuilt)
    assert result["temporal_safety"]["upstream_kline_to_l0_causality"] == "not_verified"


def test_wrong_modes_fail_closed():
    rows = [{"idx": index} for index in range(1, 5001)]

    def classifier(rows, *, force_full, **kwargs):
        return {
            "report": _outcome()["report"],
            "update_mode": "wrong" if force_full else "fallback_full",
            "requires_full_audit": True,
            "next_state": {"input_revision": f"r{len(rows)}", "count": len(rows)},
        }

    result = diagnostic.audit_failure_replay(
        {"replays": []},
        {"candidates": [], "windows": []},
        rows,
        classifier=classifier,
        analysis_adapter=lambda report, **kwargs: ({"units": [], "l0": []}, {}),
        rephase_auditor=lambda *args, **kwargs: {"candidates": [], "windows": []},
        role_rebuilder=lambda report, rows, **kwargs: [],
        state_validator=lambda state, rows, **kwargs: {"valid": True, "append_only": True},
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_manifests=False,
    )
    assert result["status"] == "failed"
    assert "force_full_not_exercised" in result["failure_categories"]
    assert "incremental_not_exercised" in result["failure_categories"]


def test_original_mismatch_manifest_and_episode_constants():
    assert diagnostic.ORIGINAL_MISMATCH_PREFIXES == (4205, 4282, 4290, 4906, 4909)
    assert diagnostic.EPISODE_STARTS == (4205, 4906)
    assert diagnostic.EPISODES == ((4205, 4290), (4906, 4909))
    assert diagnostic.ISOLATED_CALL_COUNT == 8


def test_authoritative_source_failure_manifest_is_registered_and_empty_fake_is_rejected():
    source = diagnostic._read_json(diagnostic.DEFAULT_SOURCE_PREFIX_REPORT)
    check = diagnostic._validate_failure_source(source)
    assert check["valid"] is True
    assert check["canonical_sha256"] == diagnostic.SOURCE_FAILURE_MANIFEST_SHA256
    assert diagnostic._validate_failure_source({"replays": []})["valid"] is False


def test_strict_revision_mismatch_fails_before_any_replay_call():
    source = diagnostic._read_json(diagnostic.DEFAULT_SOURCE_PREFIX_REPORT)
    rows = [{"idx": index} for index in range(1, 5021)]
    calls: list[int] = []

    def classifier(rows, **kwargs):
        calls.append(len(rows))
        raise AssertionError("revision mismatch must stop before classifier calls")

    result = diagnostic.audit_failure_replay(
        source,
        {"candidates": [], "windows": []},
        rows,
        classifier=classifier,
        algorithm_revision="wrong-revision",
        validate_inputs=False,
        strict_manifests=True,
    )
    assert result["status"] == "failed"
    assert result["failure_categories"] == ["algorithm_revision_mismatch"]
    assert result["calls"]["total"] == 0
    assert calls == []
