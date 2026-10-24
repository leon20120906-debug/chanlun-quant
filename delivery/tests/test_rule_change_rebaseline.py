from __future__ import annotations

import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.frozen_pending_incremental import (
    configured_pending_only_enabled,
    pending_only_enabled,
)
from chan_recursive_engine.pipeline.official_same_level_delivery import (
    prepare_official_same_level_bundle,
)
from chan_recursive_engine.pipeline.same_level_delivery import (
    build_authoritative_l0_to_l4_outcome,
    sidepath_algorithm_revision,
    sidepath_rule_revision,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    classify_same_level_authoritative,
)
from chan_recursive_engine.pipeline.v26_tail_scope import (
    rule_change_rebaseline_enabled,
    use_rule_change_rebaseline,
)


FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "same_level_l1_minor_endpoint_regression.json"
)


def _rows() -> list[dict]:
    return [
        dict(row)
        for row in json.loads(FIXTURE.read_text(encoding="utf-8"))["segments"][:200]
    ]


def test_rebaseline_context_preserves_configured_revision_and_resets_on_error(
    monkeypatch,
) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    monkeypatch.setenv("CHAN_PENDING_WINDOW_L2_COUNT", "2")
    algorithm_revision = sidepath_algorithm_revision()
    rule_revision = sidepath_rule_revision()

    assert configured_pending_only_enabled() is True
    assert pending_only_enabled() is True
    with pytest.raises(RuntimeError, match="sentinel"):
        with use_rule_change_rebaseline(enabled=True):
            assert rule_change_rebaseline_enabled() is True
            assert configured_pending_only_enabled() is True
            assert pending_only_enabled() is False
            assert sidepath_algorithm_revision() == algorithm_revision
            assert sidepath_rule_revision() == rule_revision
            raise RuntimeError("sentinel")
    assert rule_change_rebaseline_enabled() is False
    assert pending_only_enabled() is True


def test_normal_scope_off_still_rejects_frozen_state(monkeypatch) -> None:
    monkeypatch.delenv("CHAN_INCREMENTAL_SCOPE", raising=False)
    with pytest.raises(
        RuntimeError,
        match="pending_only_state_cannot_be_consumed_with_incremental_scope_off",
    ):
        classify_same_level_authoritative(
            [],
            previous_state={"processing_policy": "frozen_completed_pending_only_v1"},
        )


def test_verified_rule_change_rebaseline_uses_full_current_domain(monkeypatch) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    monkeypatch.setenv("CHAN_PENDING_WINDOW_L2_COUNT", "2")
    rows = _rows()
    rows[0]["is_sure"] = False
    rows[1]["is_sure"] = False
    rows[-2]["is_sure"] = False
    rows[-1]["is_sure"] = False
    cold = build_authoritative_l0_to_l4_outcome(
        rows,
        symbol="RULE_CHANGE_REBASELINE",
        force_full=True,
    )
    baseline = prepare_official_same_level_bundle(cold["bundle"])
    old_state = dict(cold["next_state"])
    old_state["processing_policy"] = "frozen_completed_pending_only_v1"

    with use_rule_change_rebaseline(enabled=True):
        rebuilt = build_authoritative_l0_to_l4_outcome(
            rows,
            symbol="RULE_CHANGE_REBASELINE",
            previous_state=old_state,
            force_full=True,
            tail_scope_baseline=baseline,
        )

    binding = rebuilt["diagnostics"]["tail_scope_binding"]
    assert binding["rule_change_rebaseline"] is True
    assert not binding["scope_errors"]
    assert rebuilt["diagnostics"]["rule_change_rebaseline"] == {
        "enabled": True,
        "old_partition_reused": False,
        "all_current_source": True,
    }
    assert rebuilt["requires_full_audit"] is True
    assert rebuilt["update_mode"] == "forced_full_recompute"
    assert rebuilt["next_state"].get("processing_policy") != (
        "frozen_completed_pending_only_v1"
    )
    official = prepare_official_same_level_bundle(rebuilt["bundle"])
    validation = validate_l0_to_l4_sidepath_bundle(official)
    assert validation["passed"] is True, validation["errors"]
    formal_l0 = official["manifest"]["coordinate_context"]["formal"]["levels"]["L0"]
    assert all(
        unit.get("is_sure") is not False
        for unit in formal_l0["final_units"]
        if unit.get("unit_type") == "walk"
    )
    l0_run = next(
        row for row in official["manifest"]["level_runs"]
        if row.get("level") == "L0"
    )
    assert l0_run["fallback_after"]["rules"]["tail3_window_completion"][
        "contract_checks"
    ]["baseline_window_starts_at_declared_boundary"] is True
