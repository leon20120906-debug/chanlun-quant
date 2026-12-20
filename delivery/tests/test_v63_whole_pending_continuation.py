"""V63 whole-pending regressions at the shared and public entry points.

EUR is a saved confirmed-segment fixture, not a causal OHLC replay. Mirrored
prices and modified last endpoints below are explicitly synthetic scenarios.
All state writes stay in pytest's temporary directory; nothing is published.
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline.frozen_pending_incremental import (
    PENDING_ONLY_POLICY,
    prepare_unpublished_baseline,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    _STATE_EPHEMERAL_BINDING_KEYS,
    _classify_recursive_level,
    _revision,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)

from .test_v60_completion_and_observation import (
    FORMAL_RULE,
    _eur_rows,
    _pending_only_state,
    _physical_eur_rows,
)


@pytest.fixture(autouse=True)
def _formal_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def _assert_whole_pending(
    entry: dict, *, start: int, end: int, direction: str = "up",
) -> dict:
    units = entry["payload"]["final_units"]
    assert all(unit["unit_type"] != "unresolved_prefix" for unit in units)
    pending = [unit for unit in units if unit["unit_type"] == "boundary_pending"]
    assert len(pending) == 1
    tail = pending[0]
    assert tail is units[-1]
    assert tail["segment_indices"] == list(range(start, end + 1))
    assert [tail["start_seg_idx"], tail["end_seg_idx"]] == [start, end]
    assert tail["direction"] == direction
    assert tail["completion_state"] == "forming"
    assert tail["is_sure"] is False
    assert tail["frozen"] is False
    assert tail["recursive_projection_blocked"] is True
    assert tail.get("completion_confirming_seg_idx") is None
    assert tail.get("completion_confirmation_witness") is None
    assert not entry["payload"].get("formal_extreme_pending")
    assert len(entry["formal_next_segments"]) == 5
    pending_indices = set(tail["segment_indices"])
    assert all(
        not pending_indices.intersection(row.get("source_level_local_indices", []))
        for row in entry["formal_next_segments"]
    )
    consumed = [i for unit in units for i in unit["segment_indices"]]
    supplied = [row["idx"] for row in entry["payload"]["segments"]]
    assert consumed == supplied
    assert len(consumed) == len(set(consumed))
    return tail


@pytest.mark.parametrize("level_name", ["L0", "L1", "L2", "L3"])
@pytest.mark.parametrize("end", [93, 94, 95])
def test_v63_shared_levels_keep_one_pending_after_pullback(
    level_name: str, end: int,
) -> None:
    # Exercise the common solver with the same admissible source geometry at
    # every execution level. This is not four independent market histories.
    rows = [row for row in _eur_rows() if row["idx"] <= end]
    entry = _classify_recursive_level(rows, symbol="EURUSD", level_name=level_name)
    tail = _assert_whole_pending(entry, start=93, end=end)
    assert tail["start_price"] == 1.02805
    assert tail["end_price"] == rows[-1]["p2"]
    if end >= 94:
        observation = entry["payload"]["provisional_extreme_observation"]
        assert observation["status"] == "active"
        assert observation["formal_partition_unchanged"] is True
        assert observation["formal_completion"] is False
        assert observation["formal_projection"] is False


@pytest.mark.parametrize("mirror", [False, True], ids=["up", "down_mirror"])
@pytest.mark.parametrize("confirmed", [False, True], ids=["live", "confirmed"])
@pytest.mark.parametrize("last_price", [1.03089, 1.03113, 1.03150],
                         ids=["pullback", "equal_extreme", "new_extreme"])
def test_v63_live_and_confirmed_extremes_keep_native_parent(
    mirror: bool, confirmed: bool, last_price: float,
) -> None:
    rows = _eur_rows()
    rows[-1].update(
        p2=last_price, low=min(rows[-1]["p1"], last_price),
        high=max(rows[-1]["p1"], last_price), is_sure=confirmed,
    )
    if mirror:
        for row in rows:
            row["p1"], row["p2"] = 3 - row["p1"], 3 - row["p2"]
            row["low"], row["high"] = 3 - row["high"], 3 - row["low"]
            row["direction"] = "down" if row["direction"] == "up" else "up"
    entry = _classify_recursive_level(rows, symbol="SYNTHETIC_EUR_TAIL", level_name="L0")
    tail = _assert_whole_pending(
        entry, start=93, end=95, direction="down" if mirror else "up",
    )
    assert tail["start_price"] == rows[23]["p1"]
    assert tail["end_price"] == rows[-1]["p2"]
    assert tail["source_atoms_all_confirmed"] is confirmed


def test_v63_public_api_and_direct_delivery_keep_whole_tail() -> None:
    # This was a real V62 failure at both public seams: an unconfirmed
    # synthetic new high invalidated the manufactured reverse pending.
    rows = _physical_eur_rows()
    rows[-1].update(p2=1.03150, high=1.03150, is_sure=False)
    outcome = production_api.build_authoritative_sidepath_outcome(
        rows, symbol="EURUSD_LIVE_NEW_HIGH", base_level="1M", force_full=True,
    )
    _assert_whole_pending(outcome["report"]["levels"][0], start=24, end=26)
    assert outcome["bundle"]["manifest"]["status"] == "ok"
    assert validate_l0_to_l4_sidepath_bundle(outcome["bundle"])["passed"] is True
    snapshot = production_api.build_official_sidepath_snapshot(
        rows, symbol="EURUSD_LIVE_NEW_HIGH", base_level="1M",
    )
    _assert_whole_pending(snapshot["analysis_report"]["levels"][0], start=24, end=26)
    assert snapshot["manifest"]["status"] == "ok"
    assert validate_l0_to_l4_sidepath_bundle(snapshot)["passed"] is True


def _complete_identity(entry: dict) -> list[dict]:
    fields = (
        "start_seg_idx", "end_seg_idx", "segment_indices", "direction",
        "start_price", "end_price", "completion_state", "completion_evidence",
        "completion_confirming_seg_idx", "completion_confirmation_witness",
    )
    return [
        {key: deepcopy(unit.get(key)) for key in fields}
        for unit in entry["payload"]["final_units"]
        if unit["unit_type"] == "walk" and unit["completion_state"] == "complete"
    ]


def test_v63_pending_only_continues_after_json_restore(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    rows = _physical_eur_rows()
    baseline_rows = deepcopy(rows[:24])
    symbol = "EURUSD_V63_JSON_REPLAY"
    baseline = production_api.build_authoritative_sidepath_outcome(
        baseline_rows, symbol=symbol, base_level="1M", force_full=True,
    )
    proof = prepare_unpublished_baseline(
        baseline, baseline_rows, symbol=symbol, base_level="1M",
        algorithm_revision=baseline["algorithm_revision"], mode="cold_full",
        scope_binding={"case": "v63_saved_source_prefix_replay"},
        formal_baseline_identity={"kind": "cold_full_no_formal"},
    )
    # Use the actual validated unpublished-baseline migration, without
    # editing policy, audit arrays or revision to manufacture a checkpoint.
    first_append = production_api.build_authoritative_sidepath_outcome(
        rows[:25], symbol=symbol, base_level="1M",
        previous_state=baseline["next_state"], tail_scope_baseline=baseline["bundle"],
        unpublished_baseline_proof=proof,
        unpublished_baseline_input_rows=baseline_rows,
    )
    reference = _complete_identity(first_append["report"]["levels"][0])
    assert len(reference) == 5
    current = first_append
    scenarios = []
    for last_price, confirmed in [(1.03089, False), (1.03150, False), (1.03150, True)]:
        source = deepcopy(rows)
        source[-1].update(p2=last_price, high=last_price, is_sure=confirmed)
        scenarios.append(source)
    scenarios.append(deepcopy(scenarios[-1]))
    for turn, source in enumerate(scenarios):
        checkpoint = tmp_path / f"v63_state_{turn}.json"
        checkpoint.write_text(json.dumps(current["next_state"], ensure_ascii=False), encoding="utf-8")
        restored = json.loads(checkpoint.read_text(encoding="utf-8"))
        assert restored["processing_policy"] == PENDING_ONLY_POLICY
        assert restored["rule_version"] == FORMAL_RULE
        original = deepcopy(restored)
        current = production_api.build_authoritative_sidepath_outcome(
            source, symbol=symbol, base_level="1M", previous_state=restored,
        )
        assert restored == original
        entry = current["report"]["levels"][0]
        _assert_whole_pending(entry, start=24, end=26)
        assert _complete_identity(entry) == reference
        assert current["bundle"]["manifest"]["status"] == "ok"
        assert validate_l0_to_l4_sidepath_bundle(current["bundle"])["passed"] is True
        assert all(
            unit.get("unit_type") != "unresolved_prefix"
            for state_level in current["next_state"]["levels"].values()
            for unit in state_level.get("final_units", [])
        )


def test_v63_rejects_v62_pending_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    rows = _physical_eur_rows()
    baseline = production_api.build_authoritative_sidepath_outcome(
        rows[:24], symbol="EURUSD_OLD_RULE", base_level="1M", force_full=True,
    )
    old_state = _pending_only_state(baseline)
    # A controlled version-mismatch fixture, not production-state migration.
    old_state["rule_version"] = "ver9_legal_whole_priority_v62_formal_extreme_pending"
    core = {
        key: value for key, value in old_state.items()
        if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
    }
    old_state["revision"] = _revision(core)
    with pytest.raises(RuntimeError, match="pending_only_single_chain_rebaseline_required:rule_version"):
        production_api.build_authoritative_sidepath_outcome(
            rows[:25], symbol="EURUSD_OLD_RULE", base_level="1M", previous_state=old_state,
        )
