"""Causal cuts in the saved L2 75–85 window and its reflected geometry."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline import frozen_pending_incremental as frozen
from chan_recursive_engine.pipeline import same_level_recursive as recursive


def _source(mirror=False):
    prices = [2.630, 2.906, 2.738, 3.053, 2.809, 3.442, 2.967, 3.488, 2.808, 3.091, 2.902, 3.785]
    start = datetime(2026, 1, 1)
    rows = []
    for offset, (p1, p2) in enumerate(zip(prices, prices[1:])):
        idx = 75 + offset
        low = 2.863 if idx == 84 else min(p1, p2)
        high = 3.057 if idx == 78 else max(p1, p2)
        if mirror:
            p1, p2 = round(8 - p1, 3), round(8 - p2, 3)
            low, high = round(8 - high, 3), round(8 - low, 3)
        rows.append({
            "idx": idx,
            "t1": str(start + timedelta(minutes=offset)),
            "t2": str(start + timedelta(minutes=offset + 1)),
            "p1": p1, "p2": p2, "low": low, "high": high,
            "direction": "up" if p2 > p1 else "down",
            "is_sure": True,
        })
    return rows


def _classify(rows):
    return recursive._classify_recursive_level(
        rows, symbol="offline", level_name="L2", fixed_classification_head=True,
    )


@pytest.mark.parametrize("mirror", [False, True])
def test_confirmed_adjacent_break_completes_three_sources_after_independent_predecessor(
    monkeypatch, mirror,
):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    rows = _source(mirror)
    before = _classify(rows[:-1])
    result = _classify(rows)
    preceding, short, following = result["payload"]["final_units"]
    assert preceding["segment_indices"] == list(range(75, 82))
    assert preceding["completion_confirmation_witness"] == (
        before["payload"]["final_units"][0]["completion_confirmation_witness"]
    )
    assert before["payload"]["final_units"][-1]["completion_state"] == "forming"
    assert short["segment_indices"] == [82, 83, 84]
    assert short["completion_state"] == "complete"
    assert short["end_price"] == rows[-2]["p2"]
    proof = short["completion_confirmation_witness"]
    assert proof["independent_predecessor_required"] is True
    assert proof["completed_candidate_terminal_is_directional_extreme"] is False
    assert proof["confirmation_effective_seg_idx"] == proof["evidence_confirmation_asof_seg_idx"] == 85
    assert following["segment_indices"] == [85]
    assert following["completion_state"] == "forming"
    projection = result["formal_next_segments"][-1]
    assert projection["source_level_local_indices"] == [82, 83, 84]
    assert projection["p2"] == rows[-2]["p2"]
    assert projection["low"] == min(row["low"] for row in rows[-4:-1])
    assert projection["high"] == max(row["high"] for row in rows[-4:-1])
    assert result["validation"]["confirmed_plus_pending_exactly_covers_input"] is True
    assert audit_final_same_level_walks(result["payload"])["fail_count"] == 0

    if not mirror:
        forged = deepcopy(result["payload"])
        forged["final_units"][1]["completion_confirmation_witness"].pop(
            "independent_predecessor_required",
        )
        assert audit_final_same_level_walks(forged)["fail_count"] > 0


@pytest.mark.parametrize("missing_gate", ["touch", "unconfirmed", "predecessor"])
def test_three_source_completion_requires_a_confirmed_strict_break_and_predecessor(
    monkeypatch, missing_gate,
):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    rows = _source()
    if missing_gate == "touch":
        rows[-1]["p2"] = rows[-1]["high"] = rows[-4]["p1"]
    elif missing_gate == "unconfirmed":
        rows[-1]["is_sure"] = False
    else:
        rows = rows[-4:]
    result = _classify(rows)
    assert not any(
        unit["segment_indices"] == [82, 83, 84] and unit["completion_state"] == "complete"
        for unit in result["payload"]["final_units"]
    )


def test_frozen_scope_rechecks_the_predecessor_and_protects_the_new_confirmation(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    rows = [dict(row, idx=i, name=f"seg{i}") for i, row in enumerate(_source(), 1)]
    identity = dict(symbol="offline", base_level="1M", algorithm_revision="v67-test")
    first = recursive.classify_same_level_authoritative(rows[:-1], **identity)
    state = first["next_state"]
    # Prepare a test-only checked baseline from the freshly audited source.
    source_audits = {}
    for entry in first["report"]["levels"]:
        payload = entry["payload"]
        audit = audit_final_same_level_walks(payload)
        assert audit["fail_count"] == 0
        source_audits[entry["level"]] = frozen._materialize_projection_audit_segment_indices(
            audit, payload["segments"], level_name=entry["level"],
        )["unit_audits"]
    frozen._attach_migration_audit_coverage(state, source_audits, revision_fn=recursive._revision)
    state["processing_policy"] = frozen.PENDING_ONLY_POLICY
    state["revision"] = recursive._revision({
        key: value for key, value in state.items()
        if key != "revision" and key not in recursive._STATE_EPHEMERAL_BINDING_KEYS
    })

    confirmed = frozen.classify_frozen_pending_only(
        rows, previous_state=state, common_window_start=None, **identity,
    )
    level = confirmed["report"]["levels"][0]
    original = first["report"]["levels"][0]["payload"]["final_units"][0]
    previous, short, forming = level["payload"]["final_units"]
    assert previous["segment_indices"] == original["segment_indices"] == list(range(1, 8))
    assert previous["completion_confirmation_witness"] == original["completion_confirmation_witness"]
    assert short["segment_indices"] == [8, 9, 10]
    proof = short["completion_confirmation_witness"]
    assert proof["independent_predecessor_required"] is True
    assert proof["confirmation_effective_seg_idx"] == 11
    assert forming["segment_indices"] == [11]
    assert forming["completion_state"] == "forming"
    assert [row["source_level_local_indices"] for row in level["formal_next_segments"]] == [
        list(range(1, 8)), [8, 9, 10],
    ]
    assert level["validation"]["confirmed_plus_pending_exactly_covers_input"] is True

    last = rows[-1]
    append = dict(
        idx=12, name="seg12", t1=last["t2"],
        t2=str(datetime.fromisoformat(last["t2"]) + timedelta(minutes=1)),
        direction="down", p1=last["p2"], p2=3.4, low=3.4, high=last["p2"], is_sure=True,
    )
    next_state = confirmed["next_state"]
    later = frozen.classify_frozen_pending_only(
        [*rows, append], previous_state=next_state, common_window_start=None, **identity,
    )
    assert later["report"]["levels"][0]["payload"]["final_units"][1][
        "completion_confirmation_witness"
    ] == proof
    tampered = deepcopy(rows)
    tampered[-1]["high"] += 0.05
    with pytest.raises(RuntimeError, match="pending_only_frozen_dependency"):
        frozen.classify_frozen_pending_only(
            [*tampered, append], previous_state=next_state, common_window_start=None, **identity,
        )
