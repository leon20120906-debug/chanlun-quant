"""Real unpublished-baseline replay for an audited, unconfirmed XAU head.

Prices and source confirmation flags are the saved XAU input's first 26 segs.
This is not an OHLC first-knowable replay or a published MT5 checkpoint.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")


@lru_cache(maxsize=1)
def _saved_xau() -> list[dict]:
    root = Path(__file__).resolve().parents[2]
    source = root / "data/v22/inputs/XAUUSD_KL_TYPE_K_1M/input.json"
    return json.loads(source.read_text(encoding="utf-8"))["segments"][:26]


def _cold_baseline() -> tuple[list[dict], dict, object]:
    rows = deepcopy(_saved_xau()[:24])
    baseline = production_api.build_authoritative_sidepath_outcome(
        rows, symbol="XAU_HISTORICAL_PREFIX", base_level="1M", force_full=True,
    )
    proof = frozen.prepare_unpublished_baseline(
        baseline, rows, symbol="XAU_HISTORICAL_PREFIX", base_level="1M",
        algorithm_revision=baseline["algorithm_revision"], mode="cold_full",
        scope_binding={"case": "saved_xau_audited_unconfirmed_head"},
        formal_baseline_identity={"kind": "cold_full_no_formal"},
    )
    return rows, baseline, proof


def _first_update(rows: list[dict], baseline: dict, proof: object) -> dict:
    return production_api.build_authoritative_sidepath_outcome(
        rows, symbol="XAU_HISTORICAL_PREFIX", base_level="1M",
        previous_state=baseline["next_state"],
        tail_scope_baseline=baseline["bundle"],
        unpublished_baseline_proof=proof,
        unpublished_baseline_input_rows=rows,
    )


def _complete_proofs(entry: dict) -> list[dict]:
    fields = (
        "segment_indices", "start_price", "end_price", "direction",
        "completion_state", "completion_confirmation_witness",
    )
    return [
        {key: deepcopy(unit.get(key)) for key in fields}
        for unit in entry["payload"]["final_units"]
        if unit.get("unit_type") == "walk" and unit.get("completion_state") == "complete"
    ]


def test_real_xau_audited_prefix_same_input_append_and_json_restore(tmp_path: Path) -> None:
    rows, baseline, proof = _cold_baseline()
    original_state = deepcopy(baseline["next_state"])
    original_rows = deepcopy(rows)
    reference = _complete_proofs(baseline["report"]["levels"][0])
    assert len(reference) == 4
    assert reference[-1]["segment_indices"] == list(range(14, 19))
    assert reference[-1]["completion_confirmation_witness"]["confirmation_effective_seg_idx"] == 23
    current = _first_update(rows, baseline, proof)
    assert baseline["next_state"] == original_state
    assert rows == original_rows
    for count in (24, 25, 26, 26):
        checkpoint = tmp_path / f"xau_{count}.json"
        checkpoint.write_text(json.dumps(current["next_state"]), encoding="utf-8")
        restored = json.loads(checkpoint.read_text(encoding="utf-8"))
        old = deepcopy(restored)
        source = deepcopy(_saved_xau()[:count])
        current = production_api.build_authoritative_sidepath_outcome(
            source, symbol="XAU_HISTORICAL_PREFIX", base_level="1M",
            previous_state=restored,
        )
        assert restored == old
        assert current["update_mode"] == "pending_only"
        assert validate_l0_to_l4_sidepath_bundle(current["bundle"])["passed"]
        l0 = current["report"]["levels"][0]
        assert _complete_proofs(l0)[:len(reference)] == reference
        units = l0["payload"]["final_units"]
        assert units[0]["unit_type"] == "historical_prefix_residual"
        assert units[0]["segment_indices"] == [1, 2]
        assert [idx for unit in units for idx in unit["segment_indices"]] == list(range(1, count + 1))
        audits = l0["payload"]["fallback_repair"]["after_audit"]["unit_audits"]
        checked = [row["frozen_dependency_revalidation"] for row in audits if "frozen_dependency_revalidation" in row]
        assert len(checked) >= len(reference)
        assert all(row["classification_domain_start_seg_idx"] == 3 for row in checked)
        assert all(row["excluded_historical_prefix_range"] == [1, 2] for row in checked)


@pytest.mark.parametrize("change", ["historical_price", "completed_source_unconfirmed", "dependency_source_unconfirmed"])
def test_real_xau_mutated_frozen_or_certificate_source_remains_rejected(change: str) -> None:
    rows, baseline, proof = _cold_baseline()
    current = _first_update(rows, baseline, proof)
    source = deepcopy(rows)
    if change == "historical_price":
        source[0]["p2"] += 0.1
        source[1]["p1"] = source[0]["p2"]
        for row in source[:2]:
            row["low"], row["high"] = min(row["p1"], row["p2"]), max(row["p1"], row["p2"])
    elif change == "completed_source_unconfirmed":
        source[8]["is_sure"] = False
    else:
        # Seg20 is outside completed geometry (which now ends at 18), but
        # inside the fixed-core transition proof through confirmed seg23.
        source[19]["is_sure"] = False
    state = json.loads(json.dumps(current["next_state"]))
    original = deepcopy(state)
    with pytest.raises(RuntimeError, match="pending_only_frozen_(input|dependency)"):
        production_api.build_authoritative_sidepath_outcome(
            source, symbol="XAU_HISTORICAL_PREFIX", base_level="1M", previous_state=state,
        )
    assert state == original


@pytest.mark.parametrize("change", ["missing_exclusion", "missing_anchor", "wrong_range", "wrong_audit_range", "wrong_audit_status"])
def test_historical_domain_requires_original_bound_exclusion_evidence(change: str) -> None:
    _, baseline, _ = _cold_baseline()
    # Negative helper-level tampering: no altered object is admitted as a
    # successful checkpoint and no revision/policy is rewritten to bless it.
    entry = deepcopy(baseline["report"]["levels"][0])
    units = deepcopy(entry["payload"]["final_units"][:-1])
    prefix = units[0]
    source = deepcopy(entry["payload"]["segments"])
    audits = entry["payload"]["fallback_repair"]["after_audit"]["unit_audits"]
    audited = next(row for row in audits if row["final_unit_id"] == prefix["final_unit_id"])
    if change == "missing_exclusion":
        prefix.pop("historical_prefix_excluded")
    elif change == "missing_anchor":
        prefix.pop("left_anchor_evidence")
    elif change == "wrong_range":
        prefix["historical_prefix_range"] = [1, 3]
    elif change == "wrong_audit_range":
        audited["end_seg_idx"] = 3
    else:
        audited["status"] = "pass"
    with pytest.raises(RuntimeError, match="pending_only_historical_prefix_domain_invalid"):
        frozen._revalidate_frozen_dependencies(entry, units, source, source, level_name="L0")


def test_historical_exclusion_does_not_skip_an_internal_unconfirmed_gap() -> None:
    _, baseline, _ = _cold_baseline()
    entry = baseline["report"]["levels"][0]
    units = entry["payload"]["final_units"][:-1]
    source = entry["payload"]["segments"]
    current = deepcopy(source)
    current[8]["is_sure"] = False
    confirmed, excluded = frozen._confirmed_dependency_domain(
        entry, units, source, current, level_name="L0",
    )
    assert excluded == [1, 2]
    assert [row["idx"] for row in confirmed] == list(range(3, 9))
    with pytest.raises(RuntimeError, match="pending_only_frozen_dependency"):
        frozen._revalidate_frozen_dependencies(entry, units, source, current, level_name="L0")


def test_already_confirmed_history_preserves_old_domain_without_new_anchor_gate() -> None:
    _, baseline, _ = _cold_baseline()
    entry = deepcopy(baseline["report"]["levels"][0])
    units = deepcopy(entry["payload"]["final_units"][:-1])
    source = deepcopy(entry["payload"]["segments"])
    # Explicit synthetic compatibility variant: both snapshots have a fully
    # confirmed head. Such a head never required any new source-domain skip.
    for row in source[:2]:
        row["is_sure"] = True
    units[0].pop("left_anchor_evidence")
    audited = next(row for row in entry["payload"]["fallback_repair"]["after_audit"]["unit_audits"] if row["final_unit_id"] == units[0]["final_unit_id"])
    audited["issue_types"] = ["cold_short_pending_historical_prefix_verified"]
    confirmed, excluded = frozen._confirmed_dependency_domain(
        entry, units, source, deepcopy(source), level_name="L0",
    )
    assert excluded is None
    assert confirmed == frozen._confirmed_prefix(source)
    assert [row["idx"] for row in confirmed] == list(range(1, 25))


def test_confirmed_head_with_audited_domain_exclusion_skips_excluded_prefix() -> None:
    _, baseline, _ = _cold_baseline()
    entry = deepcopy(baseline["report"]["levels"][0])
    units = deepcopy(entry["payload"]["final_units"][:-1])
    source = deepcopy(entry["payload"]["segments"])
    for row in source[:2]:
        row["is_sure"] = True
    confirmed, excluded = frozen._confirmed_dependency_domain(
        entry, units, source, deepcopy(source), level_name="L0",
    )
    assert excluded == [1, 2]
    assert [row["idx"] for row in confirmed] == list(range(3, 25))

    mutated = deepcopy(source)
    mutated[0]["p1"] = float(mutated[0]["p1"]) + 1.0
    with pytest.raises(RuntimeError, match="pending_only_historical_prefix_source_changed"):
        frozen._confirmed_dependency_domain(
            entry, units, source, mutated, level_name="L0",
        )

    tampered_units = deepcopy(units)
    tampered_units[0].pop("left_anchor_evidence")
    with pytest.raises(RuntimeError, match="pending_only_historical_prefix_domain_invalid"):
        frozen._confirmed_dependency_domain(
            entry, tampered_units, source, deepcopy(source), level_name="L0",
        )


def test_excluded_sources_cannot_hide_a_completion_dependency() -> None:
    _, baseline, _ = _cold_baseline()
    entry = deepcopy(baseline["report"]["levels"][0])
    units = deepcopy(entry["payload"]["final_units"][:-1])
    source = entry["payload"]["segments"]
    # Explicitly malicious certificate for this helper test: an excluded row
    # is not a confirmed witness and must remain unavailable to proof reuse.
    units[1]["completion_confirmation_witness"]["confirmation_root_range"] = [1, 2]
    with pytest.raises(RuntimeError, match="pending_only_frozen_dependency_missing"):
        frozen._revalidate_frozen_dependencies(entry, units, source, source, level_name="L0")


def test_no_completed_walk_needs_no_completion_dependency_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args, **kwargs):
        raise AssertionError("no completion certificate needs a source-domain read")
    monkeypatch.setattr(frozen, "_confirmed_dependency_domain", unexpected)
    historical = {"unit_type": "historical_prefix_residual", "is_sure": False}
    assert frozen._revalidate_frozen_dependencies({}, [historical], [], [], level_name="L0") == {}
