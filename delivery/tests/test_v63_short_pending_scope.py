"""Ordinary short native pending proves its physical input, not a completed head.

The gold windows are exact saved seg slices, not causal OHLC replays.  All
delivery and baseline checks stay in memory; nothing is published to MT5.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.frozen_pending_incremental import prepare_unpublished_baseline
from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


SYMBOL = "XAUUSD_SAVED_SHORT_SCOPE"


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


@lru_cache(maxsize=2)
def _gold_outcome(start: int, end: int) -> tuple[list[dict], dict]:
    source = Path(__file__).parent / "fixtures/ver9_xauusd_l0.json"
    saved = json.loads(source.read_text(encoding="utf-8"))["segments"]
    rows = [row for row in saved if start <= row["idx"] <= end]
    assert [row["idx"] for row in rows] == list(range(start, end + 1))
    return rows, production_api.build_authoritative_sidepath_outcome(
        rows, symbol=SYMBOL, base_level="1M", force_full=True,
    )


@pytest.mark.parametrize("start,end,level,completed", [
    (5626, 5642, "L1", 2),
    (5608, 5727, "L2", 20),
])
def test_saved_gold_short_level_audit_delivery_and_unpublished_baseline(
    start: int, end: int, level: str, completed: int,
) -> None:
    rows, outcome = _gold_outcome(start, end)
    snapshot = deepcopy(outcome)
    entries = outcome["report"]["levels"]
    assert entries[-1]["level"] == level
    assert len(entries[0]["formal_next_segments"]) == completed
    for entry in entries:
        assert audit_final_same_level_walks(entry["payload"])["fail_count"] == 0
    short = entries[-1]["payload"]
    pending, = short["final_units"]
    assert pending["segment_indices"] == [1, 2]
    assert pending["forming_kind"] == "raw_pending"
    assert pending["completion_state"] == "forming"
    assert pending["is_sure"] is False
    assert pending["recursive_projection_blocked"] is True
    assert entries[-1]["formal_next_segments"] == []
    assert short["whole_priority_diagnostics"]["left_boundary_anchor"]["anchor_start_seg_idx"] is None
    assert not short["whole_priority_diagnostics"]["cold_short_pending_initialization"]["activated"]
    assert validate_l0_to_l4_sidepath_bundle(outcome["bundle"])["passed"]
    official = production_api.prepare_validated_official_sidepath_bundle(outcome["bundle"])
    assert official["validation"]["passed"]
    assert official["contract_proof"].matches(official["bundle"])
    assert prepare_unpublished_baseline(
        outcome, rows, symbol=SYMBOL, base_level="1M",
        algorithm_revision=outcome["algorithm_revision"], mode="cold_full",
        scope_binding={"case": "saved_gold_ordinary_short_native_input"},
        formal_baseline_identity={"kind": "cold_full_no_formal"},
    ) is not None
    assert outcome == snapshot


@pytest.mark.parametrize("change", [
    "scope_start", "scope_source_indices", "unit_indices", "source_geometry",
    "source_time", "source_envelope", "source_confirmation", "source_same_direction", "completed_state",
    "completion_certificate", "frozen", "formal_projection", "candidate_projection",
    "root_qualification", "cold_short_claim", "forged_anchor_with_projection",
])
def test_short_native_input_tampering_still_fails_independent_audit(change: str) -> None:
    _, outcome = _gold_outcome(5626, 5642)
    payload = deepcopy(outcome["report"]["levels"][-1]["payload"])
    unit = payload["final_units"][0]
    tail = payload["whole_priority_diagnostics"]["tail_window_optimization"]
    source = payload["segments"]
    if change == "scope_start":
        tail["classification_domain_start_seg_idx"] = 2
    elif change == "scope_source_indices":
        tail["scope_evidence"]["current_source_segment_indices"] = [2]
    elif change == "unit_indices":
        unit["segment_indices"] = [1]
    elif change == "source_geometry":
        source[0]["p1"] -= 1
        source[0]["low"] = min(source[0]["low"], source[0]["p1"])
    elif change == "source_time":
        source[1]["t1"] = "2026.08.11 16:12:00"
    elif change == "source_envelope":
        source[0]["low"] = source[0]["p2"] + 1
    elif change == "source_confirmation":
        source[0]["is_sure"] = False
    elif change == "source_same_direction":
        source[1]["p2"] = source[1]["p1"] + 1
        source[1]["high"] = source[1]["p2"]
        source[1]["direction"] = "up"
        source[1]["dir"] = "UP"
        unit["end_price"] = source[1]["p2"]
        with pytest.raises(ValueError, match="source segment directions must alternate"):
            audit_final_same_level_walks(payload)
        return
    elif change == "completed_state":
        unit["completion_state"] = "complete"
    elif change == "completion_certificate":
        unit["completion_evidence"] = {"forged": True}
    elif change == "frozen":
        unit["frozen"] = True
    elif change == "formal_projection":
        payload["confirmed_l1_segments"] = [deepcopy(source[0])]
    elif change == "candidate_projection":
        payload["candidate_l1_segments"] = [deepcopy(source[0])]
    elif change == "root_qualification":
        unit["root_qualification"] = "natural_q0"
    elif change == "forged_anchor_with_projection":
        payload["whole_priority_diagnostics"]["left_boundary_anchor"]["anchor_start_seg_idx"] = 1
        payload["confirmed_l1_segments"] = [deepcopy(source[0])]
    else:
        tail["cold_short_pending_initialization"]["activated"] = True
    assert audit_final_same_level_walks(payload)["fail_count"] > 0


@pytest.mark.parametrize("fixed_frontier", [False, True])
@pytest.mark.parametrize("prices", [[0.0, 10.0], [10.0, 0.0], [0.0, 10.0, 6.0], [10.0, 0.0, 4.0]])
def test_one_or_two_sources_are_only_pending(
    prices: list[float], fixed_frontier: bool,
) -> None:
    rows = [{
        "idx": i + 1, "p1": a, "p2": b, "low": min(a, b), "high": max(a, b),
        "t1": f"2026.01.01 00:0{i}:00", "t2": f"2026.01.01 00:0{i + 1}:00",
        "direction": "up" if b > a else "down", "is_sure": True,
    } for i, (a, b) in enumerate(zip(prices, prices[1:]))]
    payload = classify_l0_whole_priority(
        rows, symbol="SYNTHETIC_ORDINARY_SHORT", base_level="L0",
        endpoint_policy="legacy_compatible", fixed_classification_head=fixed_frontier,
    )
    audit = audit_final_same_level_walks(payload)
    assert audit["fail_count"] == 0
    scope = audit["rules"]["tail3_window_completion"]["ordinary_short_native_input_scope"]
    assert scope["passed"] is True
    assert scope["classification_head_kind"] == (
        "fixed_frontier" if fixed_frontier else "ordinary_unanchored"
    )
    assert audit["rules"]["cold_short_pending_initialization"]["required"] is False
    unit, = payload["final_units"]
    assert unit["completion_state"] == "forming"
    assert unit["is_sure"] is False
    assert unit["recursive_projection_blocked"] is True
    assert "completion_evidence" not in unit
    assert not payload["confirmed_l1_segments"]
    assert not payload["candidate_l1_segments"]


@pytest.mark.parametrize("change", ["completion_state", "frozen", "projection", "anchor_source"])
def test_fixed_short_frontier_cannot_grant_completion_freeze_or_projection(change: str) -> None:
    rows = [{
        "idx": 1, "p1": 10.0, "p2": 20.0, "low": 10.0, "high": 20.0,
        "t1": "2026.01.01 00:00:00", "t2": "2026.01.01 00:01:00",
        "direction": "up", "is_sure": True,
    }]
    payload = classify_l0_whole_priority(
        rows, symbol="SYNTHETIC_FIXED_SHORT", base_level="L0",
        endpoint_policy="legacy_compatible", fixed_classification_head=True,
    )
    if change == "completion_state":
        payload["final_units"][0]["completion_state"] = "complete"
    elif change == "frozen":
        payload["final_units"][0]["frozen"] = True
    elif change == "projection":
        payload["confirmed_l1_segments"] = deepcopy(rows)
    else:
        payload["whole_priority_diagnostics"]["left_boundary_anchor"]["head_anchor_original"] = 2
    assert audit_final_same_level_walks(payload)["fail_count"] > 0


def _cold_short_payload() -> dict:
    # Synthetic genuine V52 exception: three-source ordinary input has no
    # legal whole origin; authorized cold initialization retains prefix1 and
    # selects the physical two-source suffix2-3. It is not an ordinary input
    # consisting of only two sources.
    prices = [6.0, 10.0, 0.0, 5.0]
    rows = [{
        "idx": i + 1, "p1": a, "p2": b, "low": min(a, b), "high": max(a, b),
        "t1": f"2026.01.01 00:0{i}:00", "t2": f"2026.01.01 00:0{i + 1}:00",
        "direction": "up" if b > a else "down", "is_sure": True,
    } for i, (a, b) in enumerate(zip(prices, prices[1:]))]
    with use_cold_full_initialization(enabled=True):
        return classify_l0_whole_priority(
            rows, symbol="SYNTHETIC_COLD_SHORT_SCOPE", base_level="L0",
            endpoint_policy="legacy_compatible",
        )


def test_genuine_cold_short_still_requires_its_original_authorization() -> None:
    payload = _cold_short_payload()
    audit = audit_final_same_level_walks(payload)
    assert audit["fail_count"] == 0
    assert audit["rules"]["cold_short_pending_initialization"]["required"] is True
    assert audit["rules"]["cold_short_pending_initialization"]["passed"] is True
    payload["whole_priority_diagnostics"]["tail_window_optimization"]["scope_evidence"]["cold_full_initialization"] = False
    audit = audit_final_same_level_walks(payload)
    assert audit["fail_count"] > 0
    assert "cold_short_pending_scope_not_verified" in audit["rules"]["cold_short_pending_initialization"]["issue_types"]


def test_long_input_suffix_cannot_claim_ordinary_full_short_input() -> None:
    payload = _cold_short_payload()
    # Strip the real cold certificate and excluded prefix, but retain all
    # three actual sources. Declaring the last two the full input cannot give
    # them the ordinary short-input audit exception.
    payload["final_units"] = [payload["final_units"][-1]]
    payload["final_units"][0].pop("cold_short_pending_initialization")
    diagnostics = payload["whole_priority_diagnostics"]
    diagnostics["left_boundary_anchor"] = {
        "status": "no_source_confirmed_extreme_anchor_yet",
        "anchor_start_seg_idx": None,
    }
    diagnostics.pop("cold_short_pending_initialization", None)
    tail = diagnostics["tail_window_optimization"]
    tail.pop("cold_short_pending_initialization", None)
    tail["baseline_path_source"] = "current_unfrozen_classifier_input"
    tail["scope_evidence"] = {
        "source_closure": True, "current_unfrozen_classifier_input": True,
        "current_source_segment_indices": [2, 3],
        "original_tail_completed_walk_count": 0, "original_tail_pending_count": 1,
        "retained_source_edge_count": 0,
    }
    for key in ("baseline_path_edges", "baseline_window_edges"):
        tail[key] = [{
            "start_seg_idx": 2, "end_seg_idx": 3, "unit_type": "boundary_pending",
            "direction": "", "basis": "current_unfrozen_classifier_input",
        }]
    assert audit_final_same_level_walks(payload)["fail_count"] > 0
