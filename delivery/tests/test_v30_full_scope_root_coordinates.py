from __future__ import annotations

import copy
import json
from pathlib import Path

from chan_recursive_engine.pipeline.official_same_level_delivery import (
    prepare_official_same_level_bundle,
)
from chan_recursive_engine.pipeline.same_level_delivery import (
    build_authoritative_l0_to_l4_outcome,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "same_level_l1_minor_endpoint_regression.json"
)


def _head_and_tail_unconfirmed_rows() -> list[dict]:
    rows = [
        dict(row)
        for row in json.loads(FIXTURE.read_text(encoding="utf-8"))["segments"][:200]
    ]
    rows[0]["is_sure"] = False
    rows[-2]["is_sure"] = False
    rows[-1]["is_sure"] = False
    return rows


def _append_unconfirmed_atom(rows: list[dict]) -> list[dict]:
    appended = copy.deepcopy(rows)
    previous = appended[-1]
    direction = "down" if float(previous["p2"]) > float(previous["p1"]) else "up"
    span = max(1.0, abs(float(previous["p2"]) - float(previous["p1"])))
    p1 = float(previous["p2"])
    p2 = p1 - span if direction == "down" else p1 + span
    appended.append(
        {
            "idx": int(previous["idx"]) + 1,
            "t1": previous["t2"],
            "t2": "2099.01.01 00:01:00",
            "p1": p1,
            "p2": p2,
            "low": min(p1, p2),
            "high": max(p1, p2),
            "dir": direction.upper(),
            "direction": direction,
            "is_sure": False,
        }
    )
    return appended


def _formal_stitch_then_append(rows: list[dict]) -> list[dict]:
    stitched = [copy.deepcopy(row) for row in rows[1:]]
    for idx, row in enumerate(stitched, 1):
        row["idx"] = idx
    return _append_unconfirmed_atom(stitched)


def _change_confirmed_fixed_prefix(rows: list[dict]) -> list[dict]:
    changed = copy.deepcopy(rows)
    left = changed[2]
    right = changed[3]
    turn = float(left["p2"])
    span = min(abs(turn - float(left["p1"])), abs(float(right["p2"]) - turn))
    delta = max(span * 0.01, 1e-6)
    changed_turn = turn - delta if float(left["p2"]) > float(left["p1"]) else turn + delta
    left["p2"] = changed_turn
    right["p1"] = changed_turn
    return changed


def test_repeated_full_and_append_preserve_physical_root_coordinates() -> None:
    rows = _head_and_tail_unconfirmed_rows()
    with use_cold_full_initialization(enabled=True):
        cold = build_authoritative_l0_to_l4_outcome(
            rows, symbol="HEAD200_SCOPE", force_full=True
        )
    baseline = prepare_official_same_level_bundle(cold["bundle"])
    assert validate_l0_to_l4_sidepath_bundle(baseline)["passed"] is True
    assert len(baseline["levels"]["L0"]["segments"]) == 197

    repeated = build_authoritative_l0_to_l4_outcome(
        rows,
        symbol="HEAD200_SCOPE",
        force_full=True,
        tail_scope_baseline=baseline,
    )
    repeated_bundle = prepare_official_same_level_bundle(repeated["bundle"])
    assert validate_l0_to_l4_sidepath_bundle(repeated_bundle)["passed"] is True
    assert len(repeated_bundle["levels"]["L0"]["segments"]) == 197
    assert repeated_bundle["levels"]["L0"]["segments"][0][
        "source_root_l0_segment_indices"
    ] == [2]
    assert all(
        unit.get("is_sure") is not False
        for unit in repeated_bundle["manifest"]["coordinate_context"]["formal"]["levels"]["L0"]["final_units"]
        if unit.get("unit_type") == "walk"
    )

    appended = build_authoritative_l0_to_l4_outcome(
        _append_unconfirmed_atom(rows),
        symbol="HEAD200_SCOPE",
        previous_state=cold["next_state"],
        force_full=False,
        tail_scope_baseline=baseline,
    )
    appended_bundle = prepare_official_same_level_bundle(appended["bundle"])
    assert validate_l0_to_l4_sidepath_bundle(appended_bundle)["passed"] is True
    binding = appended["diagnostics"]["tail_scope_binding"]
    assert binding["level_status"]["L0"] == "resolved"
    assert appended["update_mode"] != "stable_noop"
    assert appended["report"]["levels"][0]["input_segment_count"] == 201

    stitched = build_authoritative_l0_to_l4_outcome(
        _formal_stitch_then_append(rows),
        symbol="HEAD200_SCOPE",
        previous_state=cold["next_state"],
        force_full=False,
        tail_scope_baseline=baseline,
    )
    stitched_bundle = prepare_official_same_level_bundle(stitched["bundle"])
    assert validate_l0_to_l4_sidepath_bundle(stitched_bundle)["passed"] is True
    assert stitched["update_mode"] != "stable_noop"
    assert stitched["diagnostics"]["tail_scope_binding"]["level_status"]["L0"] == "resolved"
    assert stitched["report"]["levels"][0]["input_segment_count"] == 200
    assert stitched_bundle["levels"]["L0"]["segments"][0][
        "source_root_l0_segment_indices"
    ] == [1]


def test_confirmed_change_before_fixed_anchor_is_rejected() -> None:
    rows = _head_and_tail_unconfirmed_rows()
    with use_cold_full_initialization(enabled=True):
        cold = build_authoritative_l0_to_l4_outcome(
            rows, symbol="HEAD200_SCOPE_CHANGED", force_full=True
        )
    baseline = prepare_official_same_level_bundle(cold["bundle"])
    changed = build_authoritative_l0_to_l4_outcome(
        _change_confirmed_fixed_prefix(rows),
        symbol="HEAD200_SCOPE_CHANGED",
        force_full=True,
        tail_scope_baseline=baseline,
    )
    errors = changed["diagnostics"]["tail_scope_binding"]["scope_errors"]["L0"]
    assert "input_prefix_changed_before_fixed_source_anchor" in errors

    confirmed_head = copy.deepcopy(rows)
    confirmed_head[0]["is_sure"] = True
    changed_head = build_authoritative_l0_to_l4_outcome(
        confirmed_head,
        symbol="HEAD200_SCOPE_CHANGED",
        force_full=True,
        tail_scope_baseline=baseline,
    )
    head_errors = changed_head["diagnostics"]["tail_scope_binding"]["scope_errors"]["L0"]
    assert "confirmed_input_before_baseline_formal_head" in head_errors
