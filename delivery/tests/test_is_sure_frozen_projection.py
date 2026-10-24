"""Regression checks for source ``is_sure`` defaults and formal projection."""

from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.formal_walk_confirmation import (
    confirmed_reverse_successor,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_recursive_level,
    _formal_next_segments,
    canonicalize_root_l0_segments,
)
from chan_recursive_engine.pipeline.frozen_pending_incremental import (
    _refresh_last_frozen_projection_lifecycle,
)
from test_reverse_bsp_earliest_completion import nasdaq_current_rows


def _rows(size: int, *, omit_idx: int | None = None):
    rows = deepcopy(nasdaq_current_rows()[:size])
    for offset, row in enumerate(rows):
        row["t1"] = f"2026-01-01 00:{offset:02d}:00"
        row["t2"] = f"2026-01-01 00:{offset + 1:02d}:00"
        if row["idx"] == omit_idx:
            row.pop("is_sure", None)
    return rows


def _classify(monkeypatch, rows):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")
    return _classify_recursive_level(
        rows,
        symbol="NASDAQ_IS_SURE",
        level_name="L2",
        fixed_classification_head=True,
    )


def _walk_signature(entry):
    return [
        (
            unit["start_seg_idx"],
            unit["end_seg_idx"],
            unit.get("completion_confirming_seg_idx"),
            (unit.get("completion_confirmation_witness") or {}).get(
                "confirmation_channel"
            ),
        )
        for unit in entry["payload"]["final_units"]
        if unit.get("unit_type") == "walk"
    ]


def _formal_signature(entry):
    return [
        (
            tuple(row["source_level_local_indices"]),
            row["direction"],
            row["p1"],
            row["p2"],
            row["is_sure"],
        )
        for row in entry["formal_next_segments"]
    ]


def test_source_is_sure_truth_table_is_strict_without_materializing_default():
    missing = canonicalize_root_l0_segments(
        [{"idx": 79, "p1": 1.0, "p2": 2.0, "direction": "up"}]
    )[0]
    assert "is_sure" not in missing

    assert canonicalize_root_l0_segments(
        [{"idx": 79, "p1": 1.0, "p2": 2.0, "direction": "up", "is_sure": True}]
    )[0]["is_sure"] is True
    assert canonicalize_root_l0_segments(
        [{"idx": 79, "p1": 1.0, "p2": 2.0, "direction": "up", "is_sure": False}]
    )[0]["is_sure"] is False

    for invalid in (None, 0, 1, "true"):
        with pytest.raises(ValueError, match="is_sure"):
            canonicalize_root_l0_segments(
                [{
                    "idx": 79,
                    "p1": 1.0,
                    "p2": 2.0,
                    "direction": "up",
                    "is_sure": invalid,
                }]
            )


def test_missing_reverse_successor_has_same_confirmation_semantics_as_true():
    walk = {"end_seg_idx": 81, "direction": "up"}
    pending = {"unit_type": "boundary_pending", "start_seg_idx": 82}
    base = {"idx": 82, "p1": 25836.9, "p2": 24809.4, "direction": "down"}

    assert confirmed_reverse_successor(walk, pending, {82: dict(base)})
    assert confirmed_reverse_successor(
        walk, pending, {82: {**base, "is_sure": True}}
    )
    assert not confirmed_reverse_successor(
        walk, pending, {82: {**base, "is_sure": False}}
    )


@pytest.mark.parametrize("size", [5, 13])
def test_missing_and_true_keep_v43_cut_confirmation_and_formal_projection(
    monkeypatch, size
):
    explicit_true = _classify(monkeypatch, _rows(size))
    missing = _classify(monkeypatch, _rows(size, omit_idx=82))

    assert _walk_signature(missing) == _walk_signature(explicit_true)
    assert _formal_signature(missing) == _formal_signature(explicit_true)
    assert explicit_true["payload"]["final_units"][0]["end_seg_idx"] == 81
    assert explicit_true["payload"]["final_units"][0][
        "completion_confirming_seg_idx"
    ] == 83


def test_frozen_predecessor_lifecycle_recovers_without_changing_walk(monkeypatch):
    from chan_recursive_engine.pipeline import formal_walk_confirmation as confirmation

    rows = canonicalize_root_l0_segments(_rows(13, omit_idx=85))
    real_successor = confirmation.confirmed_reverse_successor

    def legacy_successor(walk, pending, segment_by_idx):
        next_idx = int(walk.get("end_seg_idx", -1)) + 1
        successor = segment_by_idx.get(next_idx)
        if not successor or successor.get("is_sure") is not True:
            return False
        return real_successor(walk, pending, segment_by_idx)

    monkeypatch.setattr(confirmation, "confirmed_reverse_successor", legacy_successor)
    legacy_entry = _classify(monkeypatch, rows)
    monkeypatch.setattr(confirmation, "confirmed_reverse_successor", real_successor)

    frozen_units = deepcopy(
        [
            unit
            for unit in legacy_entry["payload"]["final_units"]
            if unit.get("unit_type") == "walk"
        ]
    )
    frozen_before = deepcopy(frozen_units)
    assert len(legacy_entry["formal_next_segments"]) == 1

    current_input = deepcopy(rows)
    old_pending = next(
        unit
        for unit in legacy_entry["payload"]["final_units"]
        if unit.get("unit_type") == "boundary_pending"
    )
    refreshed = _refresh_last_frozen_projection_lifecycle(
        legacy_entry["next_segments"],
        frozen_units=frozen_units,
        old_pending_start=7,
        old_pending_unit=old_pending,
        current_input=current_input,
        current_units=legacy_entry["payload"]["final_units"],
        level_name="L0",
        level_payload=legacy_entry["payload"],
    )

    assert frozen_units == frozen_before
    assert len(_formal_next_segments(refreshed)) == 2
    assert [row["source_final_unit_id"] for row in refreshed] == [0, 1]
    recovered = next(row for row in refreshed if row["source_final_unit_id"] == 1)
    assert recovered["is_sure"] is True
    assert recovered["source_walk_right_boundary_pending_range"] == [7, 13]

    duplicate = [*legacy_entry["next_segments"], deepcopy(legacy_entry["next_segments"][-1])]
    with pytest.raises(RuntimeError, match="frozen_projection_identity_invalid"):
        _refresh_last_frozen_projection_lifecycle(
            duplicate,
            frozen_units=frozen_units,
            old_pending_start=7,
            old_pending_unit=old_pending,
            current_input=current_input,
            current_units=legacy_entry["payload"]["final_units"],
            level_name="L0",
            level_payload=legacy_entry["payload"],
        )

