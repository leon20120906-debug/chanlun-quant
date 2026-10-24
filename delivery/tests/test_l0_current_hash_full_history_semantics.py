"""Focused regression tests for the full-history parity signature and seam fallback."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from scripts.audit.audit_l0_l1_current_hash_full_history import _semantic_signature
import chan_recursive_engine.pipeline.same_level_recursive as same_level_recursive_module
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_incremental_report,
    canonicalize_root_l0_segments,
    classify_same_level_authoritative,
    validate_same_level_state,
)


def _semantic_outcome() -> dict:
    unit = {
        "final_unit_id": 17,
        "label": "ignored-unit-label",
        "source_layer": "ignored-layer",
        "unit_type": "walk",
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "start_price": 99.0,
        "end_price": 103.0,
        "segment_indices": [1, 2, 3],
        "segment_count": 3,
        "direction": "up",
        "is_sure": True,
        "confirmation": "confirmed",
        "status": "confirmed",
        "recursive_projection_blocked": False,
    }
    projected = {
        "idx": 1,
        "name": "ignored-segment-name",
        "source_final_unit_id": 17,
        "source_final_unit_label": "ignored-source-label",
        "source_layer": "ignored-layer",
        "source_root_l0_segment_indices": [11, 12, 13],
        "source_level_local_indices": [1, 2, 3],
        "p1": 100.0,
        "p2": 102.0,
        "high": 103.0,
        "low": 99.0,
        "segment_count": 3,
        "direction": "up",
        "dir": "UP",
        "is_sure": True,
        "confirmation_status": "confirmed",
        "confirmation_state": "confirmed",
    }
    return {
        "report": {
            "levels": [
                {
                    "level": "L0",
                    "input_segment_count": 3,
                    "output_segment_count": 1,
                    "payload": {
                        "segment_count": 3,
                        "final_units": [unit],
                        "classifier_segments": [{"diagnostic": "ignored"}],
                        "fallback_repair": {"diagnostic": "ignored"},
                        "audit": {"diagnostic": "ignored"},
                        "pre_fallback_final_units": [{"diagnostic": "ignored"}],
                        "intermediate": {"diagnostic": "ignored"},
                    },
                    "next_segments": [projected],
                    "formal_next_segments": [dict(projected)],
                    "timings_ms": {"total": 1},
                    "runtime": {"pid": 1},
                }
            ]
        }
    }


def test_diagnostic_and_identity_metadata_do_not_change_public_semantic_hash() -> None:
    baseline = _semantic_signature(_semantic_outcome())
    changed = copy.deepcopy(_semantic_outcome())
    payload = changed["report"]["levels"][0]["payload"]
    payload["classifier_segments"][0]["diagnostic"] = "changed"
    payload["fallback_repair"]["diagnostic"] = "changed"
    payload["audit"]["diagnostic"] = "changed"
    payload["pre_fallback_final_units"][0]["diagnostic"] = "changed"
    payload["intermediate"]["diagnostic"] = "changed"
    changed["report"]["levels"][0]["payload"]["final_units"][0].update(
        {
            "final_unit_id": 999,
            "label": "changed-label",
            "source_layer": "changed-layer",
        }
    )
    changed["report"]["levels"][0]["next_segments"][0].update(
        {"idx": 999, "name": "changed-name", "source_final_unit_id": 999}
    )
    changed["report"]["levels"][0]["timings_ms"]["total"] = 999
    changed["report"]["levels"][0]["runtime"] = {"pid": 999}

    actual = _semantic_signature(changed)
    assert actual["sha256"] == baseline["sha256"]
    assert actual["component_sha256"] == baseline["component_sha256"]


def test_public_range_direction_confirmation_and_projection_flags_change_hash() -> None:
    baseline = _semantic_signature(_semantic_outcome())
    mutations = (
        ("range", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(end_seg_idx=5)),
        ("start_price", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(start_price=98.0)),
        ("end_price", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(end_price=104.0)),
        ("root_indices", "L0.next_segments", lambda outcome: outcome["report"]["levels"][0]["next_segments"][0].update(source_root_l0_segment_indices=[11, 12, 14])),
        ("root_range", "L0.next_segments", lambda outcome: outcome["report"]["levels"][0]["next_segments"][0].update(source_root_range=[11, 14])),
        ("local_indices", "L0.next_segments", lambda outcome: outcome["report"]["levels"][0]["next_segments"][0].update(source_level_local_indices=[1, 2, 4])),
        ("local_range", "L0.next_segments", lambda outcome: outcome["report"]["levels"][0]["next_segments"][0].update(source_level_range=[1, 4])),
        ("segment_count", "L0.next_segments", lambda outcome: outcome["report"]["levels"][0]["next_segments"][0].update(segment_count=5)),
        ("direction", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(direction="down")),
        ("is_sure", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(is_sure=False)),
        ("confirmation", "L0.next_segments", lambda outcome: outcome["report"]["levels"][0]["next_segments"][0].update(confirmation_status="pending")),
        ("blocked", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(recursive_projection_blocked=True)),
        ("pending", "L0.final_units", lambda outcome: outcome["report"]["levels"][0]["payload"]["final_units"][0].update(unit_type="boundary_pending")),
    )
    for name, component, mutate in mutations:
        changed = copy.deepcopy(_semantic_outcome())
        mutate(changed)
        actual = _semantic_signature(changed)
        assert actual["sha256"] != baseline["sha256"], name
        assert actual["component_sha256"][component] != baseline["component_sha256"][component], name


def test_l0_global_repair_does_not_publish_a_tail_stitch() -> None:
    fixture = Path(__file__).parents[2] / "artifacts" / "l0_trend_visualization" / "eurusd_l0_latest_500_segments.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"][:40]
    canonical_rows = canonicalize_root_l0_segments(rows)
    pending = {
        "final_unit_id": 0,
        "unit_type": "boundary_pending",
        "dynamic": True,
        "start_seg_idx": 1,
        "end_seg_idx": 10,
        "segment_indices": list(range(1, 11)),
        "source_root_l0_segment_indices": list(range(1, 11)),
        "segment_count": 10,
        "direction": "up",
    }
    previous_state = {
        "levels": {
            "L0": {
                "segments": canonical_rows,
                "final_units": [pending],
                "next_segments": [],
            }
        }
    }

    result = _classify_incremental_report(
        previous_state,
        rows,
        symbol="EURUSD",
        root_start=20,
        level_root_starts={"L0": 20},
    )

    assert result is None


def test_public_authoritative_l0_repair_falls_back_to_complete_full_result() -> None:
    """An L0 seam proof failure must use the public full-recompute fallback."""
    fixture = (
        Path(__file__).parents[2]
        / "artifacts"
        / "l0_trend_visualization"
        / "eurusd_l0_latest_500_segments.json"
    )
    rows = json.loads(fixture.read_text(encoding="utf-8"))['segments']
    initial_rows = rows[:100]
    appended_rows = rows[:102]

    first = classify_same_level_authoritative(
        initial_rows,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
    )
    previous_state = copy.deepcopy(first["next_state"])
    # Keep the input revision valid, but make the persisted L0 base-frontier
    # geometry disagree with the newly computed full frontier.  This is the
    # real public-entry trigger for ``base_prefix_geometry_changed`` and does
    # not alter the production input or the dependency calculation.
    previous_state["levels"]["L0"]["pre_fallback_final_units"][0]["start_price"] += 0.123
    core = {
        key: value
        for key, value in previous_state.items()
        if key != "revision"
        and key not in same_level_recursive_module._STATE_EPHEMERAL_BINDING_KEYS
    }
    previous_state["revision"] = same_level_recursive_module._revision(core)

    outcome = classify_same_level_authoritative(
        appended_rows,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        previous_state=previous_state,
    )

    assert outcome["update_mode"] == "fallback_full"
    assert outcome["requires_full_audit"] is True
    assert outcome["diagnostics"]["reason"] == "incremental_seam_uncertain"
    assert outcome["report"].get("levels")
    assert outcome["next_state"].get("levels")
    assert outcome["next_state"]["input_segment_count"] == len(appended_rows)
    assert validate_same_level_state(
        outcome["next_state"],
        appended_rows,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
    )["valid"] is True
