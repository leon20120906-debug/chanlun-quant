"""User-corrected completion boundaries, with source-preserving variants.

The three fixtures are unchanged saved segs. Gold's first two segs and BTC's
last two segs retain their original False confirmation flags. Prefix checks
only supply rows available in that prefix; they are not OHLC causal replay.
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
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


CHANNEL = "formal_center_opposite_core_crossing_completion"
CASES = {
    "gold": {"symbol": "XAUUSD", "start": 14, "end": 18, "return": 19, "confirm": 23, "tail_end": 24},
    "btc": {"symbol": "BTCUSD", "start": 20349, "end": 20357, "return": 20358, "confirm": 20358, "tail_end": 20361},
    "eur": {"symbol": "EURUSD", "start": 93, "end": 95, "return": None, "confirm": None, "tail_end": 95},
}


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


@lru_cache(maxsize=1)
def _saved() -> dict:
    path = Path(__file__).parent / "fixtures/v64_general_completion_cases.json"
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def _rows(case: str) -> list[dict]:
    return deepcopy(_saved()[case]["segments"])


def _assert_source_and_projection(entry: dict, *, incremental: bool = False) -> None:
    payload = entry["payload"]
    units = payload["final_units"]
    source = [row["idx"] for row in payload["segments"]]
    consumed = [idx for unit in units for idx in unit["segment_indices"]]
    assert consumed == source
    assert len(consumed) == len(set(consumed))
    assert all(unit["unit_type"] != "unresolved_prefix" for unit in units)
    completed = {
        idx for unit in units
        if unit.get("unit_type") == "walk" and unit.get("completion_state") == "complete"
        for idx in unit["segment_indices"]
    }
    for projected in entry["formal_next_segments"]:
        assert set(projected["source_level_local_indices"]).issubset(completed)
    if not incremental:
        assert audit_final_same_level_walks(payload)["fail_count"] == 0
    else:
        # Frozen entries are audited with their production scope and source
        # dependencies. Re-running a cold audit on the detached payload would
        # lose that scope and reinterpret the old decision frontier.
        audit = payload["fallback_repair"]["after_audit"]
        assert audit["fail_count"] == 0
        for unit in units:
            if unit.get("unit_type") == "walk" and unit.get("completion_state") == "complete":
                row = next(row for row in audit["unit_audits"] if row["final_unit_id"] == unit["final_unit_id"])
                assert row["status"] == "pass"


def _assert_boundary(
    entry: dict, case: str, *, offset: int = 0, mirror: bool = False,
    tail_end: int | None = None, incremental: bool = False,
) -> None:
    expected = CASES[case]
    direction = "down" if mirror else "up"
    start, end = expected["start"] + offset, expected["end"] + offset
    units = entry["payload"]["final_units"]
    if expected["confirm"] is None:
        tail_start = start
    else:
        matching = [unit for unit in units if unit["segment_indices"] == list(range(start, end + 1))]
        assert len(matching) == 1, [(u["start_seg_idx"], u["end_seg_idx"], u.get("completion_state")) for u in units]
        complete = matching[0]
        assert complete["unit_type"] == "walk"
        assert complete["completion_state"] == "complete"
        assert complete["is_sure"] is True
        assert complete["direction"] == direction
        witness = complete["completion_confirmation_witness"]
        assert witness["confirmation_channel"] == CHANNEL
        event = expected["confirm"] + offset
        assert complete["completion_confirming_seg_idx"] == event
        assert witness["confirmation_effective_seg_idx"] == event
        assert witness["formal_center_crossing"]["return_global_idx"] == expected["return"] + offset
        transition = witness["fixed_core_nine_member_transition"]
        members = transition["center_member_global_indices"]
        assert len(members) == 9
        assert members == list(range(members[0], event + 1))
        source_end = entry["payload"]["segments"][-1]["idx"]
        assert event <= witness["evidence_confirmation_asof_seg_idx"] <= source_end
        if "boundary_decision_asof_seg_idx" in witness:
            assert event <= witness["boundary_decision_asof_seg_idx"] <= source_end
        assert any(row["source_level_local_indices"] == complete["segment_indices"] for row in entry["formal_next_segments"])
        tail_start = end + 1
        direction = "up" if mirror else "down"
    tail, = [unit for unit in units if unit["unit_type"] == "boundary_pending"]
    last = expected["tail_end"] if tail_end is None else tail_end
    assert tail["segment_indices"] == list(range(tail_start, last + offset + 1))
    assert tail is units[-1]
    assert tail["direction"] == direction
    assert tail["completion_state"] == "forming"
    assert tail["is_sure"] is False
    assert tail.get("frozen") is False
    assert tail["recursive_projection_blocked"] is True
    assert tail.get("completion_confirmation_witness") is None
    _assert_source_and_projection(entry, incremental=incremental)


@pytest.mark.parametrize("case", ["gold", "btc", "eur"])
def test_saved_user_boundaries_shared_public_and_independent_audit(case: str) -> None:
    rows = _rows(case)
    original = deepcopy(rows)
    shared = _classify_recursive_level(rows, symbol=CASES[case]["symbol"], level_name="L0")
    _assert_boundary(shared, case)
    outcome = production_api.build_authoritative_sidepath_outcome(
        rows, symbol=CASES[case]["symbol"], base_level="1M", force_full=True,
    )
    _assert_boundary(outcome["report"]["levels"][0], case, offset=1 - rows[0]["idx"])
    for entry in outcome["report"]["levels"]:
        _assert_source_and_projection(entry)
    assert validate_l0_to_l4_sidepath_bundle(outcome["bundle"])["passed"]
    assert rows == original
    if case == "btc":
        assert [row["idx"] for row in rows if row.get("is_sure") is False] == [20360, 20361]
        watch = outcome["bundle"]["watch_segments_by_level"]["L0"]
        assert [row["source_root_l0_segment_indices"][0] for row in watch if row.get("is_sure") is False] == [20360, 20361]


@pytest.mark.parametrize("case", ["gold", "btc", "eur"])
@pytest.mark.parametrize("variant", ["renamed", "shifted_indices", "positive_affine", "mirror"])
def test_boundaries_are_not_symbol_number_or_price_scale_rules(case: str, variant: str) -> None:
    rows = _rows(case)
    shift = 25000 if variant == "shifted_indices" else 0
    factor, intercept = ((-1.0, 1000000.0) if variant == "mirror" else (2.5, 17.0) if variant == "positive_affine" else (1.0, 0.0))
    for row in rows:
        row["idx"] += shift
        for key in ("source_root_l0_segment_indices", "source_level_local_indices"):
            if key in row:
                row[key] = [idx + shift for idx in row[key]]
        if "source_original_idx" in row:
            row["source_original_idx"] += shift
        if "name" in row:
            row["name"] = f"seg{row['idx']}"
        lo, hi = row["low"], row["high"]
        row["p1"], row["p2"] = factor * row["p1"] + intercept, factor * row["p2"] + intercept
        row["low"], row["high"] = sorted((factor * lo + intercept, factor * hi + intercept))
        row["direction"] = "up" if row["p2"] > row["p1"] else "down"
        if "dir" in row:
            row["dir"] = row["direction"].upper()
    symbol = "UNRELATED_MARKET_LABEL" if variant == "renamed" else CASES[case]["symbol"]
    shared = _classify_recursive_level(rows, symbol=symbol, level_name="L0")
    _assert_boundary(shared, case, offset=shift, mirror=variant == "mirror")


@pytest.mark.parametrize("case", ["gold", "btc"])
@pytest.mark.parametrize("level_name", ["L1", "L2", "L3"])
def test_new_completion_uses_the_shared_recursive_execution_levels(case: str, level_name: str) -> None:
    # The same admissible source geometry exercises each shared execution
    # level. These are not separate real histories at three higher periods.
    entry = _classify_recursive_level(_rows(case), symbol="SHARED_RECURSIVE_COMPLETION", level_name=level_name)
    _assert_boundary(entry, case)


@pytest.mark.parametrize("case,ends", [
    ("gold", [18, 19, 20, 21, 22, 23, 24]),
    ("btc", [20357, 20358, 20359, 20360, 20361]),
])
def test_completion_first_appears_at_confirmed_fixed_core_nine_members(case: str, ends: list[int]) -> None:
    all_rows = _rows(case)
    expected = CASES[case]
    for end in ends:
        rows = [row for row in all_rows if row["idx"] <= end]
        entry = _classify_recursive_level(rows, symbol="PREFIX_WITHOUT_FUTURE_ROWS", level_name="L0")
        if end < expected["confirm"]:
            tail, = [u for u in entry["payload"]["final_units"] if u["unit_type"] == "boundary_pending"]
            assert tail["segment_indices"] == list(range(expected["start"], end + 1))
            assert tail["completion_state"] == "forming"
            assert not any(u.get("completion_state") == "complete" and u["start_seg_idx"] >= expected["start"] for u in entry["payload"]["final_units"])
            _assert_source_and_projection(entry)
        else:
            _assert_boundary(entry, case, tail_end=end)


@pytest.mark.parametrize("case", ["gold", "btc"])
@pytest.mark.parametrize("change", ["unconfirmed_return", "touch_core", "inside_core"])
def test_new_channel_needs_confirmed_strict_core_crossing(case: str, change: str) -> None:
    expected = CASES[case]
    rows = [row for row in _rows(case) if row["idx"] <= expected["confirm"]]
    core = (1838.53, 1842.17) if case == "gold" else (76090.57, 76325.99)
    return_position = next(i for i, row in enumerate(rows) if row["idx"] == expected["return"])
    returning = rows[return_position]
    if change == "unconfirmed_return":
        for row in rows[return_position:]:
            row["is_sure"] = False
    else:
        returning["p2"] = core[0] if change == "touch_core" else sum(core) / 2
        affected = [returning]
        if return_position + 1 < len(rows):
            rows[return_position + 1]["p1"] = returning["p2"]
            affected.append(rows[return_position + 1])
        for row in affected:
            row["low"], row["high"] = sorted((row["p1"], row["p2"]))
    entry = _classify_recursive_level(rows, symbol="SYNTHETIC_RETURN_NEGATIVE", level_name="L0")
    candidates = [u for u in entry["payload"]["final_units"] if u.get("completion_state") == "complete" and u["segment_indices"] == list(range(expected["start"], expected["end"] + 1))]
    assert _native_channel_witness(rows, expected["start"], expected["end"]) is None
    assert all(unit["completion_confirmation_witness"]["confirmation_channel"] != CHANNEL for unit in candidates)
    if change == "unconfirmed_return":
        assert not candidates
    elif candidates:
        # Changing gold's return to inside the core makes sources19--21 a
        # legal strict reverse with its own old completion channel. The new
        # channel must reject; that independently valid channel may remain.
        _assert_source_and_projection(entry)
    # A changed physical source may be explicitly blocked by another hard
    # gate. That rejection must retain exact coverage and cannot grant this
    # target completion or projection.
    units = entry["payload"]["final_units"]
    assert [idx for unit in units for idx in unit["segment_indices"]] == [row["idx"] for row in rows]
    if not candidates:
        assert not any(row["source_level_local_indices"] == list(range(expected["start"], expected["end"] + 1)) for row in entry["formal_next_segments"])


def test_three_source_shape_without_formal_center_cannot_use_core_crossing() -> None:
    prices = [0.0, 10.0, 6.0, 12.0, 5.0]
    rows = [{
        "idx": idx + 1, "p1": a, "p2": b, "low": min(a, b), "high": max(a, b),
        "direction": "up" if b > a else "down", "is_sure": True,
        "t1": f"2026-01-01 00:0{idx}:00", "t2": f"2026-01-01 00:0{idx + 1}:00",
    } for idx, (a, b) in enumerate(zip(prices, prices[1:]))]
    entry = _classify_recursive_level(rows, symbol="SYNTHETIC_NO_FORMAL_CENTER", level_name="L0")
    assert all((u.get("completion_confirmation_witness") or {}).get("confirmation_channel") != CHANNEL for u in entry["payload"]["final_units"])
    _assert_source_and_projection(entry)


def _synthetic_rows(prices: list[float], *, mirror: bool = False) -> list[dict]:
    values = [20.0 - price for price in prices] if mirror else prices
    return [{
        "idx": idx + 1, "p1": a, "p2": b, "low": min(a, b), "high": max(a, b),
        "direction": "up" if b > a else "down", "is_sure": True,
        "t1": f"2026-01-01 00:{idx:02d}:00", "t2": f"2026-01-01 00:{idx + 1:02d}:00",
    } for idx, (a, b) in enumerate(zip(values, values[1:]))]


def _native_channel_witness(rows: list[dict], start_idx: int, end_idx: int) -> dict | None:
    from chan_recursive_engine.pipeline import l0_whole_priority as whole
    from chan_recursive_engine.pipeline.formal_center_crossing_completion import formal_center_crossing_completion_witness
    from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext

    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    raw, _ = whole.build_candidates(rows, third_bsp_context=context)
    strict, _ = whole._v27_extreme_reverse_filtered_graph(rows, raw, third_bsp_context=context)
    start = next(i for i, row in enumerate(rows) if row["idx"] == start_idx)
    end = next(i for i, row in enumerate(rows) if row["idx"] == end_idx)
    candidate = next(row for row in strict[start] if row["end_offset"] == end)
    by_idx = {row["idx"]: row for row in rows}
    return formal_center_crossing_completion_witness(
        rows, strict, candidate, third_bsp_context=context,
        tail_hard_gates=lambda tail: whole._v45_confirmed_return_tail_hard_gates_pass(tail, third_bsp_context=context, segment_by_idx=by_idx),
        segment_by_idx=by_idx,
    )


@pytest.mark.parametrize("mirror", [False, True])
def test_absorbable_five_member_center_crossing_does_not_finish_or_freeze(mirror: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rows = _synthetic_rows([0.0, 10.0, 4.0, 8.0, 3.0, 12.0, 2.0, 13.0], mirror=mirror)
    def check(entry: dict, end: int, *, incremental: bool = False) -> None:
        unit, = entry["payload"]["final_units"]
        assert unit["segment_indices"] == list(range(1, end + 1))
        assert unit["unit_type"] == "boundary_pending"
        assert unit["completion_state"] == "forming"
        assert unit["direction"] == ("down" if mirror else "up")
        assert unit.get("frozen") is False
        assert unit.get("completion_confirmation_witness") is None
        assert entry["formal_next_segments"] == []
        _assert_source_and_projection(entry, incremental=incremental)
    for end in (5, 6, 7):
        check(_classify_recursive_level(rows[:end], symbol="ABSORBABLE_CORE", level_name="L0"), end)
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    baseline_rows = rows[:5]
    baseline = production_api.build_authoritative_sidepath_outcome(baseline_rows, symbol="ABSORBABLE_CORE", base_level="1M", force_full=True)
    proof = prepare_unpublished_baseline(
        baseline, baseline_rows, symbol="ABSORBABLE_CORE", base_level="1M", algorithm_revision=baseline["algorithm_revision"],
        mode="cold_full", scope_binding={"case": "legal_five_member_core_continuation"}, formal_baseline_identity={"kind": "cold_full_no_formal"},
    )
    current = production_api.build_authoritative_sidepath_outcome(
        rows[:6], symbol="ABSORBABLE_CORE", base_level="1M", previous_state=baseline["next_state"],
        tail_scope_baseline=baseline["bundle"], unpublished_baseline_proof=proof,
        unpublished_baseline_input_rows=baseline_rows,
    )
    check(current["report"]["levels"][0], 6, incremental=True)
    checkpoint = tmp_path / f"absorbable_{mirror}.json"
    checkpoint.write_text(json.dumps(current["next_state"]), encoding="utf-8")
    restored = json.loads(checkpoint.read_text(encoding="utf-8")); original = deepcopy(restored)
    final = production_api.build_authoritative_sidepath_outcome(rows, symbol="ABSORBABLE_CORE", base_level="1M", previous_state=restored)
    assert restored == original
    check(final["report"]["levels"][0], 7, incremental=True)
    assert validate_l0_to_l4_sidepath_bundle(final["bundle"])["passed"]


@pytest.mark.parametrize("mirror", [False, True])
def test_absorbable_seven_member_crossing_then_new_extreme_stays_whole(mirror: bool) -> None:
    # Core2--4 extends through pair5--6 to five members. Candidate1--7
    # leaves at13; return8 crosses the same core and adds pair7--8, so
    # there are seven members. Source9 resumes the main direction at14.
    rows = _synthetic_rows(
        [0.0, 10.0, 4.0, 8.0, 3.0, 12.0, 2.0, 13.0, 1.0, 14.0], mirror=mirror,
    )
    from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext

    roles = L0ThirdBspContext(rows[:8], protect_origin_prefix=True).select_role_interpretation(
        rows[:7], apply_bsp_gate=True, preserve_non_extreme_front_members=True,
    )
    center = roles["centers"][-1]
    assert center["core_relative_offsets"] == [1, 2, 3]
    assert center["member_relative_offsets"] == [1, 2, 3, 4, 5]
    assert _native_channel_witness(rows[:8], 1, 7) is None
    for end in (7, 8, 9):
        entry = _classify_recursive_level(rows[:end], symbol="SEVEN_MEMBER_CONTINUATION", level_name="L0")
        unit, = entry["payload"]["final_units"]
        assert unit["segment_indices"] == list(range(1, end + 1))
        assert unit["unit_type"] == "boundary_pending"
        assert unit["completion_state"] == "forming"
        assert unit["direction"] == ("down" if mirror else "up")
        assert unit.get("frozen") is False
        assert unit.get("completion_confirmation_witness") is None
        assert entry["formal_next_segments"] == []
        _assert_source_and_projection(entry)


@pytest.mark.parametrize("mirror", [False, True])
def test_failed_extension_pair_cannot_be_skipped_to_collect_nine_members(mirror: bool) -> None:
    # Core2--4 has [ZD,ZG]=[4,8]. Return6 crosses it, but member8 is
    # entirely above it. Retrying after that failed pair cannot prove nine.
    rows = _synthetic_rows([0.0, 10.0, 4.0, 8.0, 3.0, 12.0, 2.0, 11.0, 9.0, 12.0, 3.0, 11.0, 2.0], mirror=mirror)
    assert _native_channel_witness(rows, 1, 5) is None


@pytest.mark.parametrize("case", ["gold", "btc"])
def test_unconfirmed_ninth_member_does_not_create_a_completed_boundary(case: str) -> None:
    expected = CASES[case]
    rows = [row for row in _rows(case) if row["idx"] <= expected["confirm"]]
    rows[-1]["is_sure"] = False
    entry = _classify_recursive_level(rows, symbol="UNCONFIRMED_NINTH_MEMBER", level_name="L0")
    units = entry["payload"]["final_units"]
    assert not any(unit.get("completion_state") == "complete" and unit["start_seg_idx"] >= expected["start"] for unit in units)
    assert [idx for unit in units for idx in unit["segment_indices"]] == [row["idx"] for row in rows]
    assert not any(set(row["source_level_local_indices"]).intersection(range(expected["start"], expected["tail_end"] + 1)) for row in entry["formal_next_segments"])


@pytest.mark.parametrize("change", ["core_boundary", "core_members", "return_price", "return_unconfirmed"])
def test_new_completion_certificate_is_rebuilt_from_actual_sources(change: str) -> None:
    entry = _classify_recursive_level(_rows("gold"), symbol="CERTIFICATE_NEGATIVE", level_name="L0")
    _assert_boundary(entry, "gold")
    payload = deepcopy(entry["payload"])
    complete = next(unit for unit in payload["final_units"] if unit["segment_indices"] == list(range(14, 19)))
    evidence = complete["completion_confirmation_witness"]["formal_center_crossing"]
    if change == "core_boundary":
        evidence["zd"] += 0.1
    elif change == "core_members":
        evidence["center_core_global_indices"] = [15, 16, 18]
    elif change == "return_price":
        evidence["return_p2"] += 0.1
    else:
        next(row for row in payload["segments"] if row["idx"] == 19)["is_sure"] = False
    assert audit_final_same_level_walks(payload)["fail_count"] > 0


@pytest.mark.parametrize("case,dependency", [("gold", "return"), ("gold", "confirm"), ("btc", "return")])
def test_frozen_completion_protects_sources_outside_completed_geometry(case: str, dependency: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    expected = CASES[case]
    rows = [row for row in _rows(case) if row["idx"] <= expected["confirm"]]
    symbol = "FROZEN_RETURN_DEPENDENCY_" + case
    baseline = production_api.build_authoritative_sidepath_outcome(rows, symbol=symbol, base_level="1M", force_full=True)
    _assert_boundary(baseline["report"]["levels"][0], case, offset=1 - rows[0]["idx"], tail_end=expected["confirm"])
    proof = prepare_unpublished_baseline(
        baseline, rows, symbol=symbol, base_level="1M", algorithm_revision=baseline["algorithm_revision"],
        mode="cold_full", scope_binding={"case": "v64_return_dependency_negative"}, formal_baseline_identity={"kind": "cold_full_no_formal"},
    )
    current = production_api.build_authoritative_sidepath_outcome(
        rows, symbol=symbol, base_level="1M", previous_state=baseline["next_state"],
        tail_scope_baseline=baseline["bundle"], unpublished_baseline_proof=proof,
        unpublished_baseline_input_rows=rows,
    )
    altered = deepcopy(rows)
    next(row for row in altered if row["idx"] == expected[dependency])["is_sure"] = False
    state = json.loads(json.dumps(current["next_state"])); original = deepcopy(state)
    with pytest.raises(RuntimeError, match="pending_only_frozen_dependency"):
        production_api.build_authoritative_sidepath_outcome(altered, symbol=symbol, base_level="1M", previous_state=state)
    assert state == original


@pytest.mark.parametrize("case", ["gold", "btc", "eur"])
def test_real_baseline_json_updates_preserve_correct_completed_boundaries(case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    rows = _rows(case)
    expected = CASES[case]
    initial_end = expected["confirm"] if expected["confirm"] is not None else 93
    base_rows = [row for row in rows if row["idx"] <= initial_end]
    symbol = "V64_REAL_JSON_CHAIN_" + case
    baseline = production_api.build_authoritative_sidepath_outcome(base_rows, symbol=symbol, base_level="1M", force_full=True)
    _assert_boundary(baseline["report"]["levels"][0], case, offset=1 - rows[0]["idx"], tail_end=initial_end)
    proof = prepare_unpublished_baseline(
        baseline, base_rows, symbol=symbol, base_level="1M", algorithm_revision=baseline["algorithm_revision"],
        mode="cold_full", scope_binding={"case": "v64_corrected_completion_replay"}, formal_baseline_identity={"kind": "cold_full_no_formal"},
    )
    current = production_api.build_authoritative_sidepath_outcome(
        base_rows, symbol=symbol, base_level="1M", previous_state=baseline["next_state"],
        tail_scope_baseline=baseline["bundle"], unpublished_baseline_proof=proof,
        unpublished_baseline_input_rows=base_rows,
    )
    completed = [deepcopy(u) for u in current["report"]["levels"][0]["payload"]["final_units"] if u.get("unit_type") == "walk" and u.get("completion_state") == "complete"]
    for end in list(range(initial_end + 1, expected["tail_end"] + 1)) + [expected["tail_end"]]:
        checkpoint = tmp_path / f"{case}_{end}.json"
        checkpoint.write_text(json.dumps(current["next_state"]), encoding="utf-8")
        state = json.loads(checkpoint.read_text(encoding="utf-8")); original = deepcopy(state)
        prefix = [row for row in rows if row["idx"] <= end]
        current = production_api.build_authoritative_sidepath_outcome(prefix, symbol=symbol, base_level="1M", previous_state=state)
        assert state == original
        entry = current["report"]["levels"][0]
        _assert_boundary(entry, case, offset=1 - rows[0]["idx"], tail_end=end, incremental=True)
        for prior in completed:
            assert next(u for u in entry["payload"]["final_units"] if u["final_unit_id"] == prior["final_unit_id"]) == prior
        assert validate_l0_to_l4_sidepath_bundle(current["bundle"])["passed"]
