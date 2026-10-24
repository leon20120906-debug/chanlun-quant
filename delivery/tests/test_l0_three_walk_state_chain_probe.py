"""Focused contract tests for the compact state-chain probe."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from scripts.audit import analyze_l0_three_walk_state_chain_probe as probe


def _rows(count: int = 5) -> list[dict[str, Any]]:
    return [{"idx": index, "p1": float(index), "p2": float(index + 1)} for index in range(1, count + 1)]


def _unit(direction: str = "up") -> dict[str, Any]:
    return {
        "root_range": [1, 3],
        "direction": direction,
        "segment_indices": [1, 2, 3],
        "segment_count": 3,
    }


def _outcome(*, direction: str = "up", state_direction: str | None = None, prefix: int = 3) -> dict[str, Any]:
    state_direction = state_direction or direction
    return {
        "report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "final_units": [_unit(direction)],
                        "next_segments": [_unit(direction)],
                        "formal_next_segments": [_unit(direction)],
                    },
                }
            ]
        },
        "update_mode": "forced_full_recompute",
        "requires_full_audit": True,
        "next_state": {
            "schema_version": "synthetic",
            "input_segment_count": prefix,
            "input_revision": f"r{prefix}",
            "algorithm_revision": "synthetic",
            "revision": f"diagnostic-r{prefix}",
            "dependency": {"root_start": 1, "root_end": prefix},
            "levels": {"L0": {"final_units": [_unit(state_direction)]}},
        },
    }


def test_forward_diff_ignores_stored_diagnostics_but_finds_exact_latent_path() -> None:
    cold = _outcome(prefix=3)
    incremental = copy.deepcopy(cold)
    incremental["next_state"]["levels"]["L0"]["final_units"][0]["direction"] = "down"
    incremental["next_state"]["dependency"]["root_start"] = 999
    incremental["next_state"]["revision"] = "other"
    incremental["next_state"]["input_revision"] = "other"
    incremental["timing_ms"] = 100
    cold["timing_ms"] = 1

    diff = probe.first_forward_state_diff(cold, incremental)
    assert diff["equal"] is False
    assert diff["path"] == "levels.L0.final_units[0].direction"
    assert diff["relevance"] == "forward_classifier_state"

    diagnostics_only = copy.deepcopy(cold)
    diagnostics_only["next_state"]["dependency"]["root_start"] = 999
    diagnostics_only["next_state"]["revision"] = "other"
    diagnostics_only["next_state"]["input_revision"] = "other"
    diagnostics_only["timing_ms"] = 100
    assert probe.first_forward_state_diff(cold, diagnostics_only)["equal"] is True


def test_forward_diff_is_path_aware_for_nested_rows_and_middle_lists() -> None:
    cold = _outcome(prefix=3)
    cold["next_state"]["levels"]["L0"]["final_units"] = [
        {"direction": "up", "root_range": [1, 3], "revision": "a"},
        {"direction": "up", "root_range": [4, 6], "dependency": {"root": 1}},
        {"direction": "up", "root_range": [7, 9]},
    ]
    incremental = copy.deepcopy(cold)
    incremental["next_state"]["levels"]["L0"]["final_units"][1]["direction"] = "down"
    diff = probe.first_forward_state_diff(cold, incremental)
    assert diff["path"] == "levels.L0.final_units[1].direction"
    assert diff["relevance"] == "forward_classifier_state"

    diagnostics_only = copy.deepcopy(cold)
    diagnostics_only["next_state"]["observations"] = {"timing_ms": 1}
    cold["next_state"]["observations"] = {"timing_ms": 0}
    diagnostics_only["next_state"]["observations"]["timing_ms"] = 99
    assert probe.first_forward_state_diff(cold, diagnostics_only)["equal"] is True


def test_sequential_probe_finds_latent_prefix_before_public_prefix_and_catches_mutation() -> None:
    calls: list[dict[str, Any]] = []

    def classifier(rows, *, previous_state, force_full, **kwargs):
        prefix = len(rows)
        calls.append({"prefix": prefix, "force_full": force_full, "previous_state": previous_state})
        if force_full:
            return _outcome(prefix=prefix)
        # Prefix 4 carries a hidden classifier-state change while its public
        # report remains equal.  That state changes the next public decision.
        if prefix == 4:
            previous_state["levels"]["L0"]["final_units"][0]["direction"] = "down"
            return _outcome(prefix=prefix, state_direction="down")
        direction = "down" if isinstance(previous_state, dict) and previous_state.get("levels", {}).get("L0", {}).get("final_units", [{}])[0].get("direction") == "down" else "up"
        result = _outcome(prefix=prefix, direction=direction, state_direction=direction)
        result["update_mode"] = "incremental"
        result["requires_full_audit"] = False
        return result

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4, 5),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["first_latent_state_difference_prefix"] == 4
    assert result["first_latent_state_difference"]["path"] == "levels.L0.final_units[0].direction"
    assert result["first_latent_state_difference"]["relevance"] == "forward_classifier_state"
    assert result["first_public_difference_prefix"] == 5
    assert result["predecessor_mutation"]["detected"] is True
    assert "predecessor_state_mutation" in result["failure_categories"]
    assert [call["prefix"] for call in calls] == [3, 4, 4, 5, 5]
    assert calls[2]["previous_state"]["input_segment_count"] == 3
    assert calls[4]["previous_state"]["input_segment_count"] == 4


def test_probe_validates_each_predecessor_and_next_state_and_fallback_is_not_verified() -> None:
    validations: list[tuple[int, bool]] = []

    def classifier(rows, *, previous_state, force_full, **kwargs):
        prefix = len(rows)
        result = _outcome(prefix=prefix)
        if not force_full:
            result["update_mode"] = "fallback_full"
            result["requires_full_audit"] = True
        return result

    def validator(state, rows, **kwargs):
        validations.append((int(state.get("input_segment_count", -1)), len(rows)))
        return {"valid": True, "append_only": int(state.get("input_segment_count", 0)) < len(rows)}

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4, 5),
        seed_prefix=3,
        classifier=classifier,
        state_validator=validator,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=True,
        strict_schedule=False,
    )
    assert result["verified"] is False
    assert result["temporal_safety"]["predecessor_incremental_state_chain_integrity"] == "not_verified"
    # seed, each cold next_state, each predecessor, each incremental next_state
    assert (3, 3) in validations
    assert (3, 4) in validations
    assert (4, 4) in validations
    assert (4, 5) in validations
    assert (5, 5) in validations


def test_next_state_count_must_equal_current_prefix_for_cold_and_incremental() -> None:
    def classifier(rows, *, previous_state, force_full, **kwargs):
        result = _outcome(prefix=3)
        if not force_full:
            result["update_mode"] = "incremental"
            result["requires_full_audit"] = False
        return result

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["replays"][1]["cold"]["state_validation"]["valid"] is False
    assert result["replays"][1]["incremental"]["state_validation"]["valid"] is False
    assert result["verified"] is False


def test_seed_wrong_mode_cannot_be_verified() -> None:
    def classifier(rows, *, previous_state, force_full, **kwargs):
        result = _outcome(prefix=len(rows))
        if force_full and len(rows) == 3:
            result["update_mode"] = "full_recompute"
            result["requires_full_audit"] = True
        elif not force_full:
            result["update_mode"] = "incremental"
            result["requires_full_audit"] = False
        return result

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["verified"] is False
    assert result["state_validation_summary"]["seed_force_full_success"] is False
    assert "seed_not_forced_full" in result["failure_categories"]


def test_exception_path_reports_predecessor_and_input_mutation() -> None:
    def classifier(rows, *, previous_state, force_full, **kwargs):
        if not force_full:
            previous_state["nested"] = {"changed": True}
            rows[0]["nested"] = {"changed": True}
            raise RuntimeError("synthetic failure")
        return _outcome(prefix=len(rows))

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["predecessor_mutation"]["detected"] is True
    assert result["replays"][1]["mutation_check"]["predecessor_state_mutated"] is True
    assert result["replays"][1]["mutation_check"]["input_rows_mutated"] is True


def test_seed_exception_input_mutation_is_retained_in_aggregate() -> None:
    def classifier(rows, *, previous_state, force_full, **kwargs):
        if force_full and len(rows) == 3:
            rows[0]["nested"] = {"changed": True}
            raise RuntimeError("seed failure")
        return _outcome(prefix=len(rows))

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["predecessor_mutation"]["detected"] is True
    assert 3 in result["predecessor_mutation"]["input_row_prefixes"]
    assert "input_predecessor_mutation" in result["failure_categories"]


def test_manifest_has_independent_lanes_and_keeps_nested_dependency_revision() -> None:
    state = _outcome(prefix=5)["next_state"]
    state["root_index_base"] = 1
    state["input_prefix_revisions"] = ["a"] * 5000
    state["highest_materialized_level"] = "L2"
    state["levels"]["L0"]["final_units"][0]["revision"] = "forward-revision"
    state["levels"]["L0"]["final_units"][0]["dependency"] = {"forward": 1}
    state["observations"] = {"timing_ms": 4}
    manifest = probe.canonical_state_manifest(state, prefix=5)
    assert set(("contract", "forward_state", "derived_dependency", "stored_dependency", "stored_revision")).issubset(manifest)
    assert manifest["contract"]["root_index_base"] == 1
    assert manifest["contract"]["input_prefix_revisions"]["count"] == 5000
    assert manifest["contract"]["highest_materialized_level"] == "L2"
    assert manifest["forward_state"]["levels"]["L0"]["final_units"]["first"][0]["revision"] == "forward-revision"
    assert manifest["forward_state"]["levels"]["L0"]["final_units"]["first"][0]["dependency"] == {"forward": 1}
    assert "observations" not in manifest["forward_state"]


def test_stored_diagnostic_lanes_are_display_only_for_verified_parity() -> None:
    def classifier(rows, *, previous_state, force_full, **kwargs):
        result = _outcome(prefix=len(rows))
        if force_full:
            return result
        result["update_mode"] = "incremental"
        result["requires_full_audit"] = False
        result["next_state"]["dependency"] = {"root_start": 999, "root_end": len(rows)}
        result["next_state"]["revision"] = "different"
        result["next_state"]["observations"] = {"timing_ms": 999}
        return result

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["lane_validity"]["stored_dependency"] is True
    assert result["lane_validity"]["stored_revision"] is True
    assert result["lane_validity"]["stored_observations"] is True
    assert result["verified"] is True


def test_first_latent_is_only_stable_public_prefix_and_forward_drift_is_separate() -> None:
    def classifier(rows, *, previous_state, force_full, **kwargs):
        prefix = len(rows)
        if force_full:
            return _outcome(prefix=prefix)
        result = _outcome(prefix=prefix, direction="down", state_direction="down")
        result["update_mode"] = "incremental"
        result["requires_full_audit"] = False
        return result

    result = probe.audit_state_chain_probe(
        _rows(),
        prefixes=(4, 5),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    # The first forward drift is at four, but it is also a public drift here,
    # so it must not be called a latent difference.
    assert result["first_forward_difference_prefix"] == 4
    assert result["first_latent_state_difference_prefix"] is None


def test_manifest_is_bounded_and_does_not_expand_large_collections() -> None:
    state = _outcome(prefix=5)["next_state"]
    state["levels"]["L0"]["large"] = list(range(5000))
    manifest = probe.canonical_state_manifest(state, prefix=5)
    encoded = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    assert len(encoded) < 25_000
    assert manifest["contract"]["input_segment_count"] == 5
    assert "derived_dependency" in manifest
    assert manifest["forward_state"]["levels"]["L0"]["large"]["count"] == 5000
    assert "values" not in manifest["forward_state"]["levels"]["L0"]["large"]


def test_large_mapping_is_bounded_and_artifact_remains_small() -> None:
    state = _outcome(prefix=5)["next_state"]
    state["levels"]["L0"]["large_mapping"] = {f"k{index}": index for index in range(5000)}
    manifest = probe.canonical_state_manifest(state, prefix=5)
    bounded = manifest["forward_state"]["levels"]["L0"]["large_mapping"]
    assert bounded["count"] == 5000
    assert "values" not in bounded
    assert len(json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))) < 25_000


def test_public_projection_comes_from_existing_failure_diagnostic() -> None:
    cold = _outcome(prefix=3)
    incremental = copy.deepcopy(cold)
    incremental["report"]["levels"][0]["payload"]["final_units"][0]["direction"] = "down"
    diff = probe.first_public_lane_diff(cold, incremental)
    assert diff["equal"] is False
    assert diff["lane"] == "partition"
    assert diff["level"] == "L0"
