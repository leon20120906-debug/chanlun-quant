"""Checkpoint-preserving root numbering through the public pending-only API.

XAU uses saved original segs 2--27; NZD uses saved segs 1--26. The zero-based
NZD variant changes only input numbering to exercise the Rust boundary rule.
These are saved-seg tests, not a causal OHLC replay or an MT5 publication.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
from chan_recursive_engine.pipeline.same_level_recursive import (
    canonicalize_root_l0_segments,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")


@lru_cache(maxsize=2)
def _saved(symbol: str) -> list[dict]:
    root = Path(__file__).resolve().parents[2]
    source = root / f"data/v22/inputs/{symbol}_KL_TYPE_K_1M/input.json"
    return json.loads(source.read_text(encoding="utf-8"))["segments"][:27]


def _source(case: str) -> list[dict]:
    if case.startswith("xau"):
        rows = deepcopy(_saved("XAUUSD")[1:27])
    else:
        rows = deepcopy(_saved("NZDUSD")[:26])
    if case == "xau_without_provenance":
        for row in rows:
            row.pop("source_root_l0_segment_indices", None)
            row.pop("source_level_local_indices", None)
    if case == "nzd_zero_based":
        for idx, row in enumerate(rows):
            row["idx"] = idx
            row.pop("source_root_l0_segment_indices", None)
            row.pop("source_level_local_indices", None)
    return rows


def _cold(rows: list[dict]) -> tuple[dict, object]:
    baseline = production_api.build_authoritative_sidepath_outcome(
        rows, symbol="OFFSET_ROOT_REPLAY", base_level="1M", force_full=True,
    )
    proof = frozen.prepare_unpublished_baseline(
        baseline, rows, symbol="OFFSET_ROOT_REPLAY", base_level="1M",
        algorithm_revision=baseline["algorithm_revision"], mode="cold_full",
        scope_binding={"case": "saved_non_one_root_identity"},
        formal_baseline_identity={"kind": "cold_full_no_formal"},
    )
    return baseline, proof


def _first_update(rows: list[dict], baseline: dict, proof: object) -> dict:
    return production_api.build_authoritative_sidepath_outcome(
        rows, symbol="OFFSET_ROOT_REPLAY", base_level="1M",
        previous_state=baseline["next_state"],
        tail_scope_baseline=baseline["bundle"],
        unpublished_baseline_proof=proof,
        unpublished_baseline_input_rows=rows,
    )


def _assert_root_identity(outcome: dict, count: int, offset: int) -> None:
    expected = list(range(1 + offset, count + 1 + offset))
    for rows in (
        outcome["next_state"]["levels"]["L0"]["segments"],
        outcome["bundle"]["watch_segments_by_level"]["L0"],
        canonicalize_root_l0_segments(outcome["effective_l0_segments"]),
    ):
        assert [row["idx"] for row in rows] == list(range(1, count + 1))
        assert [row["source_root_l0_segment_indices"] for row in rows] == [[idx] for idx in expected]
        assert [row["source_level_local_indices"] for row in rows] == [[idx] for idx in expected]
    assert validate_l0_to_l4_sidepath_bundle(outcome["bundle"])["passed"]


@pytest.mark.parametrize("case", ["xau", "xau_without_provenance", "nzd", "nzd_zero_based"])
def test_real_baseline_same_input_append_and_json_restore(case: str, tmp_path: Path) -> None:
    source = _source(case)
    initial = deepcopy(source[:24])
    baseline, proof = _cold(initial)
    old_state = deepcopy(baseline["next_state"])
    current = _first_update(initial, baseline, proof)
    assert baseline["next_state"] == old_state
    assert initial == source[:24]
    offset = 1 if case.startswith("xau") else 0
    _assert_root_identity(current, 24, offset)
    complete = [
        deepcopy(unit)
        for unit in current["report"]["levels"][0]["payload"]["final_units"]
        if unit.get("unit_type") == "walk" and unit.get("completion_state") == "complete"
    ]
    assert complete
    for count in (24, 25, 26, 26):
        checkpoint = tmp_path / f"{case}_{count}.json"
        checkpoint.write_text(json.dumps(current["next_state"]), encoding="utf-8")
        state = json.loads(checkpoint.read_text(encoding="utf-8"))
        old = deepcopy(state)
        rows = deepcopy(source[:count])
        current = production_api.build_authoritative_sidepath_outcome(
            rows, symbol="OFFSET_ROOT_REPLAY", base_level="1M", previous_state=state,
        )
        assert state == old
        assert rows == source[:count]
        assert current["update_mode"] == "pending_only"
        _assert_root_identity(current, count, offset)
        units = current["report"]["levels"][0]["payload"]["final_units"]
        for original in complete:
            retained = next(unit for unit in units if unit["final_unit_id"] == original["final_unit_id"])
            assert retained == original


def test_external_provenance_is_ignored_and_formal_window_uses_existing_anchor() -> None:
    rows = _source("xau")[:24]
    baseline, proof = _cold(rows)
    current = _first_update(rows, baseline, proof)
    # The public formal L0 window omits the unconfirmed physical head and
    # carries its own local numbering. Neither those local IDs nor untrusted
    # provenance claims may replace the checkpoint's original root identity.
    window = deepcopy(current["bundle"]["levels"]["L0"]["segments"])
    for row in window:
        row["source_root_l0_segment_indices"] = [900001, 900002]
        row["source_level_local_indices"] = [700001]
    result = production_api.build_authoritative_sidepath_outcome(
        window, symbol="OFFSET_ROOT_REPLAY", base_level="1M",
        previous_state=json.loads(json.dumps(current["next_state"])),
    )
    _assert_root_identity(result, 24, 1)


@pytest.mark.parametrize("change", ["frozen_price", "protected_tail_source_missing"])
def test_actual_source_changes_still_rejected(change: str) -> None:
    rows = _source("xau")[:24]
    baseline, proof = _cold(rows)
    current = _first_update(rows, baseline, proof)
    altered = deepcopy(rows)
    if change == "frozen_price":
        altered[4]["p2"] += 0.1
        altered[5]["p1"] = altered[4]["p2"]
        for row in altered[4:6]:
            row["low"] = min(row["p1"], row["p2"])
            row["high"] = max(row["p1"], row["p2"])
    else:
        # Original seg21 lies beyond completed geometry, inside a protected
        # completion-certificate read. It cannot disappear during rebasing.
        del altered[19]
    state = json.loads(json.dumps(current["next_state"]))
    original = deepcopy(state)
    with pytest.raises(RuntimeError, match="pending_only_frozen_(input|dependency)"):
        production_api.build_authoritative_sidepath_outcome(
            altered, symbol="OFFSET_ROOT_REPLAY", base_level="1M", previous_state=state,
        )
    assert state == original


@pytest.mark.parametrize("change", ["discontinuous", "multiple_roots", "local_mismatch", "missing", "zero", "wrong_idx"])
def test_unsupported_stored_root_mapping_is_not_guessed(change: str) -> None:
    # Negative helper-level corruption; do not forge a successful state by
    # rewriting its revision or its baseline authorization.
    rows = canonicalize_root_l0_segments(_source("xau")[:24])
    row = rows[1]
    if change == "discontinuous":
        row["source_root_l0_segment_indices"] = [8]
        row["source_level_local_indices"] = [8]
    elif change == "multiple_roots":
        row["source_root_l0_segment_indices"] = [3, 4]
    elif change == "local_mismatch":
        row["source_level_local_indices"] = [2]
    elif change == "missing":
        row.pop("source_root_l0_segment_indices")
    elif change == "zero":
        rows[0]["source_root_l0_segment_indices"] = [0]
        rows[0]["source_level_local_indices"] = [0]
    else:
        row["idx"] = 7
    with pytest.raises(RuntimeError, match="pending_only_baseline_root_mapping_invalid"):
        frozen._merge_root_input(rows, _source("xau")[:24], pending_start=19)


def test_corrupt_checkpoint_root_is_rejected_before_reuse() -> None:
    rows = _source("xau")[:24]
    baseline, proof = _cold(rows)
    current = _first_update(rows, baseline, proof)
    state = json.loads(json.dumps(current["next_state"]))
    state["levels"]["L0"]["segments"][0]["source_root_l0_segment_indices"] = [99]
    with pytest.raises(RuntimeError, match="pending_only_baseline_state_revision_invalid"):
        production_api.build_authoritative_sidepath_outcome(
            rows, symbol="OFFSET_ROOT_REPLAY", base_level="1M", previous_state=state,
        )
