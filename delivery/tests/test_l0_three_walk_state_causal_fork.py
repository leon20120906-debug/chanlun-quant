"""Focused tests for the audit-only causal state fork."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from scripts.audit import analyze_l0_three_walk_state_causal_fork as fork


def _rows(count: int = 6) -> list[dict[str, Any]]:
    return [{"idx": i, "p1": float(i), "p2": float(i + 1)} for i in range(1, count + 1)]


def _unit(direction: str = "up") -> dict[str, Any]:
    return {"root_range": [1, 3], "direction": direction, "segment_indices": [1, 2, 3]}


def _state(prefix: int, *, token: str = "a", cache: str = "same", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    state = {
        "schema_version": "synthetic",
        "root_index_base": 1,
        "input_segment_count": prefix,
        "input_revision": f"r{prefix}",
        "algorithm_revision": "synthetic",
        "revision": f"rev-{prefix}-{token}-{cache}",
        "dependency": {"root_start": 1, "root_end": prefix},
        "observations": {"timing_ms": 1},
        "persistent_token": token,
        "levels": {
            "L0": {
                "final_units": [_unit("up")],
                "classifier_final_units": [{"cache": cache}],
                "audit": {"token": token},
                "fallback_repair": {"repairs": []},
            }
        },
    }
    if extra:
        state.update(extra)
    return state


def _outcome(prefix: int, *, force_full: bool, token: str = "a", cache: str = "same", direction: str = "up", extra_state: dict[str, Any] | None = None) -> dict[str, Any]:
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
        "update_mode": "forced_full_recompute" if force_full else "incremental",
        "requires_full_audit": bool(force_full),
        "diagnostics": {"execution_token": token},
        "next_state": _state(prefix, token=token, cache=cache, extra=extra_state),
    }


def _evidence(prefixes: tuple[int, ...], mismatches: tuple[int, ...]) -> dict[str, Any]:
    revision_prefixes = (3, *prefixes)
    return {
        "schema_version": fork.state_probe.SCHEMA_VERSION,
        "diagnostic_rule_version": fork.state_probe.DIAGNOSTIC_RULE_VERSION,
        "prefix_schedule": {"seed": 3, "prefixes": list(prefixes)},
        "original_mismatch_prefixes": list(mismatches),
        "production_eligible": False,
        "input_revision_contracts": [
            {
                "prefix": prefix,
                "input_revision": fork._default_input_revision(_rows(prefix)),
            }
            for prefix in revision_prefixes
        ],
        "runner": {
            "algorithm_revision": fork._default_algorithm_revision(),
            "input_path": "synthetic",
            "input_facts": {
                "input_row_count": 6,
                "input_raw_idx_min": None,
                "input_raw_idx_max": None,
                "normalized_index_base": 1,
            },
            "input_revision": "r3",
            "root_as_of": fork.EXPECTED_AS_OF,
            "production_partition_modified": False,
        },
    }


def _run_classifier(kind: str = "converge"):
    calls: list[dict[str, Any]] = []

    def classifier(rows, *, previous_state, force_full, **kwargs):
        prefix = len(rows)
        calls.append({"prefix": prefix, "force_full": force_full, "previous_state": previous_state})
        if kind == "mutate" and not force_full and prefix == 4:
            previous_state["mutated"] = True
            rows[0]["mutated"] = True
            raise RuntimeError("synthetic mutation")
        if force_full:
            # The second full call (the independent origin) intentionally has
            # a different non-cache token for the latent/public tests.
            if kind in {"converge", "audit_only"}:
                token = "a"
            else:
                token = "b" if prefix == 3 and sum(1 for item in calls if item["force_full"] and item["prefix"] == 3) > 1 else "a"
            outcome = _outcome(prefix, force_full=True, token=token, cache="different" if token == "b" else "same")
            if kind == "audit_only":
                outcome["next_state"]["levels"]["L0"]["audit"]["audited_walk_count"] = prefix + 1
            return outcome
        prior = str((previous_state or {}).get("persistent_token") or "a")
        if kind == "drift" and prefix >= 5:
            direction = "down" if prior == "b" else "up"
        else:
            direction = "up"
        if kind == "persistent":
            token = prior
        else:
            token = prior
        outcome = _outcome(prefix, force_full=False, token=token, cache="different", direction=direction)
        if kind == "audit_only":
            outcome["next_state"]["levels"]["L0"]["audit"]["audited_walk_count"] = prefix
        return outcome

    return classifier, calls


def test_noncausal_origins_converge_and_stop() -> None:
    classifier, calls = _run_classifier("converge")
    result = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4, 5), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["status"] == "available"
    assert result["stop_reason"] == "converged"
    assert result["conclusion"] == "expected_cache_materialization_noncausal"
    assert result["converged_at"] == 4
    assert [item["prefix"] for item in calls] == [3, 3, 4, 4, 4]


def test_cold_audit_count_only_is_representation_diagnostic_and_converges() -> None:
    classifier, _ = _run_classifier("audit_only")
    result = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4, 5), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["stop_reason"] == "converged"
    assert result["conclusion"] == "expected_cache_materialization_noncausal"
    assert result["lane_validity"]["cold_oracle_public"] is True
    assert result["lane_validity"]["state_representation"] is False
    assert "cold_oracle_divergence" not in result["failure_categories"]
    assert result["representation_diagnostics"]["mismatch_count"] == 1
    paths = result["representation_diagnostics"]["mismatches"][0]["paths"]
    assert all("audited_walk_count" in path for path in paths)


def test_oracle_difference_prevents_public_stop_and_replays_schedule() -> None:
    classifier, calls = _run_classifier("drift")
    result = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4, 5, 6), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["stop_reason"] == "schedule_exhausted"
    assert result["conclusion"] == "causal_state_drift"
    assert result["public_divergence_at"] is None
    assert result["first_public_divergence_at"] == 5
    assert len(calls) == 2 + 3 * 3
    assert result["first_latent_divergence_at"] == 4


def test_persistent_non_public_state_difference_reaches_schedule_end() -> None:
    classifier, calls = _run_classifier("persistent")
    result = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4, 5, 6), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
        max_bytes=fork.SYNTHETIC_ARTIFACT_BYTES,
    )
    assert result["stop_reason"] == "schedule_exhausted"
    assert result["conclusion"] == "causal_state_drift"
    assert result["public_divergence_at"] is None
    assert len(calls) == 2 + 3 * 3
    assert fork._assert_artifact_size(
        result,
        max_bytes=fork.SYNTHETIC_ARTIFACT_BYTES,
    ) < fork.SYNTHETIC_ARTIFACT_BYTES


def test_a_b_state_drift_does_not_converge_when_cold_state_is_only_diagnostic() -> None:
    classifier, _ = _run_classifier("persistent")
    result = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4, 5, 6), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["converged_at"] is None
    assert result["stop_reason"] == "schedule_exhausted"
    assert result["lane_validity"]["cache_neutral_state"] is False
    assert result["conclusion"] == "causal_state_drift"


def test_invalid_evidence_makes_zero_classifier_calls() -> None:
    calls: list[int] = []

    def classifier(*args, **kwargs):
        calls.append(1)
        raise AssertionError("invalid evidence must stop before classifier")

    result = fork.audit_causal_fork(
        _rows(),
        evidence={"schema_version": "wrong"},
        prefixes=(4, 5),
        seed_prefix=3,
        classifier=classifier,
        strict_schedule=False,
    )
    assert result["status"] == "failed"
    assert result["conclusion"] == "evidence_invalid"
    assert result["calls"]["total"] == 0
    assert calls == []


def test_algorithm_binding_mismatch_makes_zero_classifier_calls() -> None:
    calls: list[int] = []
    evidence = _evidence((4,), (4,))
    evidence["runner"]["algorithm_revision"] = "stale-algorithm"

    def classifier(*args, **kwargs):
        calls.append(1)
        raise AssertionError("algorithm mismatch must stop before classifier")

    result = fork.audit_causal_fork(
        _rows(),
        evidence=evidence,
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        strict_schedule=False,
    )
    assert result["status"] == "failed"
    assert "evidence_algorithm_revision_mismatch" in result["failure_categories"]
    assert result["calls"]["total"] == 0
    assert calls == []


def test_input_binding_mismatch_makes_zero_classifier_calls() -> None:
    calls: list[int] = []
    evidence = _evidence((4,), (4,))

    def classifier(*args, **kwargs):
        calls.append(1)
        raise AssertionError("input mismatch must stop before classifier")

    result = fork.audit_causal_fork(
        _rows(),
        evidence=evidence,
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        current_input_path="synthetic-other",
        current_input_facts=evidence["runner"]["input_facts"],
        strict_schedule=False,
    )
    assert result["status"] == "failed"
    assert "evidence_input_path_mismatch" in result["failure_categories"]
    assert result["calls"]["total"] == 0
    assert calls == []


def test_input_revision_mismatch_after_seed_row_makes_zero_classifier_calls() -> None:
    calls: list[int] = []
    evidence = _evidence((4,), (4,))
    rows = _rows()
    # Keep path, facts and as-of unchanged; only a row after the seed prefix
    # changes, so the prefix-4 contract must reject the old evidence.
    rows[3]["p1"] = 100.0

    def classifier(*args, **kwargs):
        calls.append(1)
        raise AssertionError("post-seed input revision mismatch must stop before classifier")

    result = fork.audit_causal_fork(
        rows,
        evidence=evidence,
        prefixes=(4,),
        seed_prefix=3,
        classifier=classifier,
        input_revision=lambda current_rows: f"r{len(current_rows)}",
        algorithm_revision="synthetic",
        current_input_path="synthetic",
        current_input_facts=evidence["runner"]["input_facts"],
        strict_schedule=False,
    )
    assert result["status"] == "failed"
    assert "evidence_input_revision_mismatch" in result["failure_categories"]
    assert result["calls"]["total"] == 0
    assert calls == []


def test_deepcopy_mutation_and_exception_are_reported() -> None:
    classifier, _ = _run_classifier("mutate")
    result = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4,), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    assert result["status"] == "failed"
    assert result["mutation"]["detected"] is True
    assert "predecessor_state_mutation" in result["failure_categories"]
    assert "input_predecessor_mutation" in result["failure_categories"]
    assert result["conclusion"] == "invalid_execution"


def test_output_is_compact_and_cache_neutral_only_removes_classifier_cache() -> None:
    state = _state(5)
    state["levels"]["L0"]["classifier_final_units"] = list(range(5000))
    state["levels"]["L0"]["fallback_repair"]["repairs"] = list(range(5000))
    state["levels"]["L0"]["audit"]["classifier_final_units"] = ["retain-this"]
    projection = fork.cache_neutral_state_projection(state, prefix=5)
    encoded = json.dumps(projection, ensure_ascii=False, separators=(",", ":"))
    assert len(encoded) < 25_000
    level = projection["forward_state"]["levels"]["L0"]
    assert "classifier_final_units" not in level
    assert "fallback_repair" in json.dumps(projection, ensure_ascii=False)
    assert "retain-this" in json.dumps(level.get("audit"), ensure_ascii=False)


def _legacy_v1_report_for_reclassification() -> dict[str, Any]:
    classifier, _ = _run_classifier("converge")
    report = fork.audit_causal_fork(
        _rows(),
        evidence=_evidence((4, 5), (4,)),
        classifier=classifier,
        input_revision=lambda rows: f"r{len(rows)}",
        algorithm_revision="synthetic",
        validate_inputs=False,
        strict_schedule=False,
    )
    report["diagnostic_rule_version"] = fork.LEGACY_DIAGNOSTIC_RULE_VERSION
    report["failure_categories"] = ["cold_oracle_divergence"]
    report["conclusion"] = "causal_state_drift"
    report["stop_reason"] = "schedule_exhausted"
    report["verified"] = False
    report["lane_validity"]["cold_oracle"] = False
    for comparison in report["comparisons"]:
        oracle = comparison["cold_oracle"]
        state = oracle.pop("state_representation")
        # This is the compact v1 spelling.  The path intentionally mirrors
        # the real report's audited_walk_count-only mismatch.
        state["a"]["path"] = "cold_oracle.cache_neutral_state.a.forward_state.levels.L0.audit.audited_walk_count"
        state["b"]["path"] = "cold_oracle.cache_neutral_state.b.forward_state.levels.L0.audit.audited_walk_count"
        state["a"]["equal"] = False
        state["b"]["equal"] = False
        oracle["cache_neutral_state"] = state
    report.pop("representation_diagnostics", None)
    return report


def test_v1_reclassification_is_zero_call_non_destructive_and_digest_bound(tmp_path: Path, monkeypatch) -> None:
    source_report = _legacy_v1_report_for_reclassification()
    source_path = tmp_path / "source_v1.json"
    output_path = tmp_path / "reclassified.json"
    source_bytes = json.dumps(source_report, ensure_ascii=False, indent=2).encode("utf-8")
    source_path.write_bytes(source_bytes)

    def unexpected_root_load(*args, **kwargs):
        raise AssertionError("reclassification must not load root data")

    def unexpected_classifier(*args, **kwargs):
        raise AssertionError("reclassification must not call classifier")

    monkeypatch.setattr(fork, "_load_root_l0", unexpected_root_load)
    monkeypatch.setattr(fork, "_default_classifier", unexpected_classifier)
    result = fork.run_reclassification(source_path, json_out=output_path)

    assert source_path.read_bytes() == source_bytes
    assert output_path.exists()
    assert result["reclassification"]["source_path"] == str(source_path.resolve())
    assert result["reclassification"]["source_sha256"] == hashlib.sha256(source_bytes).hexdigest()
    assert result["reclassification"]["source_conclusion"] == "causal_state_drift"
    assert result["reclassification"]["classifier_calls_added"] == 0
    assert result["reclassification"]["source_calls"] == source_report["calls"]
    assert result["calls"] == source_report["calls"]
    assert result["conclusion"] == "expected_cache_materialization_noncausal"
    assert result["stop_reason"] == "converged"
    assert result["lane_validity"]["cold_oracle_public"] is True
    assert result["lane_validity"]["state_representation"] is False


def test_reclassification_rejects_incomplete_v1_without_writing(tmp_path: Path) -> None:
    source = _legacy_v1_report_for_reclassification()
    del source["comparisons"]
    source_path = tmp_path / "incomplete_v1.json"
    output_path = tmp_path / "should_not_exist.json"
    source_path.write_text(json.dumps(source), encoding="utf-8")
    try:
        fork.run_reclassification(source_path, json_out=output_path)
    except fork.CausalForkUnavailable as exc:
        assert "source_report_missing:comparisons" in str(exc)
    else:
        raise AssertionError("incomplete v1 report must be rejected")
    assert not output_path.exists()
