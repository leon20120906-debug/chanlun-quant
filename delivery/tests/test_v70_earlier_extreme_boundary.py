from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline.deferred_completion_selection import (
    use_completion_selection_prefix,
)
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.earlier_extreme_completion_audit import (
    ranked_best_boundary,
)
from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


FIXTURES = Path(__file__).parent / "fixtures"
CHANNEL = "earlier_extreme_completed_pair"


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def _cases() -> dict[str, list[dict]]:
    return deepcopy(json.loads(
        (FIXTURES / "v70_earlier_extreme_real_cases.json").read_text(encoding="utf-8")
    )["cases"])


def _gold() -> list[dict]:
    return deepcopy(json.loads(
        (FIXTURES / "v70_earlier_extreme_gold_pressure.json").read_text(encoding="utf-8")
    ))


def _aus_with_physical_tail() -> list[dict]:
    return _cases()["aus"] + deepcopy(json.loads(
        (FIXTURES / "v70_aus_tail.json").read_text(encoding="utf-8")
    ))


def _aus_with_excluded_unconfirmed_head_and_tail() -> tuple[list[dict], list[int]]:
    rows = _aus_with_physical_tail()
    first = rows[0]
    head: list[dict] = []
    for idx, p1, p2 in (
        (3246, 9010.0, 9000.0),
        (3247, 9000.0, float(first["p1"])),
    ):
        row = deepcopy(first)
        direction = "up" if p2 > p1 else "down"
        row.update(
            idx=idx,
            p1=p1,
            p2=p2,
            low=min(p1, p2),
            high=max(p1, p2),
            direction=direction,
            dir=direction.upper(),
            is_sure=False,
            source_level_local_indices=[idx],
            source_root_l0_segment_indices=[idx],
        )
        head.append(row)
    return head + rows, [3246, 3247]


def _classify(rows: list[dict], through: int) -> dict:
    prefix = [row for row in rows if int(row["idx"]) <= through]
    with use_cold_full_initialization(enabled=True):
        return classify_l0_whole_priority(prefix, base_level="L0")


def _units(payload: dict) -> list[tuple[str, int, int, float, float]]:
    return [
        (
            str(unit["unit_type"]),
            int(unit["start_seg_idx"]),
            int(unit["end_seg_idx"]),
            float(unit["start_price"]),
            float(unit["end_price"]),
        )
        for unit in payload["final_units"]
        if unit["unit_type"] in {"walk", "unresolved_prefix", "boundary_pending"}
    ]


def _assert_exact_source_ownership(payload: dict, rows: list[dict], through: int) -> None:
    expected = [
        int(row["idx"]) for row in rows
        if row.get("is_sure") is True and int(row["idx"]) <= through
    ]
    consumed = [
        int(idx)
        for unit in payload["final_units"]
        for idx in unit["segment_indices"]
    ]
    assert consumed == expected
    assert len(consumed) == len(set(consumed))
    for unit in payload["final_units"]:
        start, end = int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        source = [row for row in rows if start <= int(row["idx"]) <= end]
        assert float(unit["start_price"]) == float(source[0]["p1"])
        assert float(unit["end_price"]) == float(source[-1]["p2"])
        assert max(int(idx) for idx in unit["segment_indices"]) <= through


def _v70_walk(payload: dict, start: int, end: int) -> dict:
    unit, = [
        unit for unit in payload["final_units"]
        if unit["unit_type"] == "walk"
        and int(unit["start_seg_idx"]) == start
        and int(unit["end_seg_idx"]) == end
    ]
    witness = unit["completion_confirmation_witness"]
    assert witness["confirmation_channel"] == CHANNEL
    assert witness["schema"] == "v70_earlier_extreme_completion_v1"
    assert witness["earlier_range"] == [start, end]
    assert witness["anti_absorption"] == {
        "rebuilt": True, "absorbable": False,
    }
    return unit


def _assert_v70_audit(payload: dict, start: int, end: int) -> dict:
    audit = audit_final_same_level_walks(payload)
    row = next(
        row for row in audit["unit_audits"]
        if int(row["start_seg_idx"]) == start and int(row["end_seg_idx"]) == end
    )
    evidence = row["earlier_extreme_completion_audit"]
    assert row["status"] == "pass"
    assert evidence["required"] is True
    assert evidence["passed"] is True
    assert evidence["reason"] == "pass"
    assert evidence["declared_witness"] == evidence["recomputed_witness"]
    assert evidence["completion_evidence_matches"] is True
    assert evidence["completion_confirming_seg_idx_matches"] is True
    return row


def test_australia_waits_for_confirmation_then_moves_to_the_earlier_extreme() -> None:
    rows = _cases()["aus"]
    before = _classify(rows, 3267)
    assert _units(before) == [
        ("walk", 3248, 3252, 9025.9, 8970.4),
        ("boundary_pending", 3253, 3267, 8970.4, 9146.4),
    ]
    after = _classify(rows, 3268)
    assert _units(after) == [
        ("walk", 3248, 3252, 9025.9, 8970.4),
        ("walk", 3253, 3259, 8970.4, 9166.4),
        ("walk", 3260, 3264, 9166.4, 9113.4),
        ("boundary_pending", 3265, 3268, 9113.4, 9137.4),
    ]
    _v70_walk(after, 3253, 3259)
    _assert_exact_source_ownership(after, rows, 3268)
    _assert_v70_audit(after, 3253, 3259)


def test_independent_audit_rejects_a_tampered_v70_certificate() -> None:
    rows = _cases()["aus"]
    payload = _classify(rows, 3268)
    changed = deepcopy(payload)
    unit = next(
        unit for unit in changed["final_units"]
        if unit["unit_type"] == "walk" and unit["start_seg_idx"] == 3253
    )
    unit["completion_confirmation_witness"]["new_price"] += 1.0
    audit = audit_final_same_level_walks(changed)
    row = next(
        row for row in audit["unit_audits"]
        if row["start_seg_idx"] == 3253 and row["end_seg_idx"] == 3259
    )
    assert row["status"] == "fail"
    assert {
        "earlier_extreme_completion_evidence_invalid",
        "completion_confirmation_evidence_mismatch",
    }.issubset(set(row["issue_types"]))
    assert row["earlier_extreme_completion_audit"]["passed"] is False


@pytest.mark.parametrize(
    ("direction", "options", "expected"),
    [
        ("up", [(3259, 9166.4), (3261, 9166.4)], (3259, 9166.4)),
        ("up", [(3259, 9166.4), (3261, 9170.0)], (3261, 9170.0)),
        ("down", [(3259, 8970.4), (3261, 8970.4)], (3259, 8970.4)),
    ],
)
def test_independent_audit_ranking_uses_the_best_extreme_then_earlier_tie(
    direction: str,
    options: list[tuple[int, float]],
    expected: tuple[int, float],
) -> None:
    assert ranked_best_boundary(direction, options) == expected


def test_unconfirmed_physical_tail_cannot_advance_the_historical_decision() -> None:
    payload = _classify(_aus_with_physical_tail(), 3270)
    unit = _v70_walk(payload, 3253, 3259)
    witness = unit["completion_confirmation_witness"]
    assert witness["boundary_decision_asof_seg_idx"] == 3268
    assert witness["evidence_confirmation_asof_seg_idx"] == 3268
    assert witness["source_frontier"]["last_confirmed_seg_idx"] == 3268


def test_v70_audit_uses_the_declared_classification_domain_not_excluded_history() -> None:
    rows, excluded = _aus_with_excluded_unconfirmed_head_and_tail()
    payload = _classify(rows, 3270)
    tail = payload["whole_priority_diagnostics"]["tail_window_optimization"]
    assert int(tail["classification_domain_start_seg_idx"]) == 3248
    assert [int(row["idx"]) for row in payload["segments"][:2]] == excluded
    assert all(row["is_sure"] is False for row in payload["segments"][:2])
    _assert_v70_audit(payload, 3253, 3259)


@pytest.mark.parametrize("change", ["missing_domain_row", "unconfirmed_frontier", "missing_source_field"])
def test_v70_audit_rejects_an_invalid_declared_domain_source(change: str) -> None:
    rows, _excluded = _aus_with_excluded_unconfirmed_head_and_tail()
    payload = _classify(rows, 3270)
    changed = deepcopy(payload)
    unit = next(
        unit for unit in changed["final_units"]
        if unit["unit_type"] == "walk" and unit["start_seg_idx"] == 3253
    )
    witness = unit["completion_confirmation_witness"]
    if change == "missing_domain_row":
        changed["segments"] = [
            row for row in changed["segments"] if int(row["idx"]) != 3258
        ]
    elif change == "unconfirmed_frontier":
        for key in (
            "confirmation_effective_seg_idx",
            "boundary_decision_asof_seg_idx",
            "evidence_confirmation_asof_seg_idx",
            "decision_asof_seg_idx",
        ):
            witness[key] = 3270
        witness["source_frontier"] = {
            "last_confirmed_seg_idx": 3270,
            "decision_asof_seg_idx": 3270,
            "evidence_confirmation_asof_seg_idx": 3270,
        }
    else:
        next(row for row in changed["segments"] if int(row["idx"]) == 3265).pop("t1")
    audit = audit_final_same_level_walks(changed)
    row = next(
        row for row in audit["unit_audits"]
        if int(row["start_seg_idx"]) == 3253 and int(row["end_seg_idx"]) == 3259
    )
    assert row["earlier_extreme_completion_audit"]["passed"] is False


def test_protected_pair_cannot_be_recut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_recursive_engine.pipeline import earlier_extreme_boundary

    original = earlier_extreme_boundary.select_earlier_extreme_boundaries

    def protected(**kwargs):
        kwargs["protected_ranges"] = [*kwargs.get("protected_ranges", ()), [3253, 3264]]
        return original(**kwargs)

    monkeypatch.setattr(
        earlier_extreme_boundary, "select_earlier_extreme_boundaries", protected,
    )
    payload = _classify(_cases()["aus"], 3268)
    assert _units(payload)[1:3] == [
        ("walk", 3253, 3261, 8970.4, 9141.4),
        ("walk", 3262, 3264, 9141.4, 9113.4),
    ]


@pytest.mark.parametrize(
    ("shift", "factor", "intercept"),
    [(10000, 1.0, 0.0), (0, 2.5, 17.0), (0, -1.0, 20000.0)],
)
def test_rule_is_not_bound_to_market_indices_or_price_scale(
    shift: int, factor: float, intercept: float,
) -> None:
    rows = _cases()["aus"]
    for row in rows:
        row["idx"] += shift
        for key in ("source_level_local_indices", "source_root_l0_segment_indices"):
            row[key] = [int(value) + shift for value in row[key]]
        old_low, old_high = float(row["low"]), float(row["high"])
        for key in ("p1", "p2"):
            row[key] = factor * float(row[key]) + intercept
        transformed = (
            (factor * old_low + intercept, factor * old_high + intercept)
            if factor > 0
            else (factor * old_high + intercept, factor * old_low + intercept)
        )
        row["low"], row["high"] = transformed
        row["direction"] = "up" if row["p2"] > row["p1"] else "down"
        row["dir"] = row["direction"].upper()
    payload = _classify(rows, 3268 + shift)
    expected_p1 = factor * 8970.4 + intercept
    expected_p2 = factor * 9166.4 + intercept
    unit = _v70_walk(payload, 3253 + shift, 3259 + shift)
    assert float(unit["start_price"]) == pytest.approx(expected_p1)
    assert float(unit["end_price"]) == pytest.approx(expected_p2)


@pytest.mark.parametrize(
    ("name", "accepted_asof", "final_asof", "accepted", "following", "pending"),
    [
        (
            "eur_mar", 3704, 3733,
            [(3692, 3696, 1.17954, 1.16711), (3697, 3701, 1.16711, 1.16977)],
            [(3702, 3708, 1.16977, 1.15295), (3709, 3719, 1.15295, 1.1654),
             (3720, 3730, 1.1654, 1.15807)],
            (3731, 3733, 1.15807, 1.16081),
        ),
        (
            "eur_jun", 4659, 4685,
            [(4644, 4648, 1.14384, 1.13752), (4649, 4653, 1.13752, 1.13832)],
            [(4654, 4662, 1.13832, 1.13237), (4663, 4673, 1.13237, 1.13716),
             (4674, 4676, 1.13716, 1.13325)],
            (4677, 4685, 1.13325, 1.14074),
        ),
        (
            "eur_sep", 5249, 5274,
            [(5235, 5237, 1.16054, 1.16352), (5238, 5242, 1.16352, 1.16202)],
            [(5243, 5251, 1.16202, 1.16355), (5252, 5254, 1.16355, 1.16084),
             (5255, 5261, 1.16084, 1.16445), (5262, 5264, 1.16445, 1.16212),
             (5265, 5267, 1.16212, 1.16523)],
            (5268, 5274, 1.16523, 1.16357),
        ),
        (
            "eur_dec", 5992, 5997,
            [(5974, 5976, 1.08645, 1.08312), (5977, 5981, 1.08312, 1.08434)],
            [(5982, 5990, 1.08434, 1.08059)],
            (5991, 5997, 1.08059, 1.08178),
        ),
    ],
)
def test_accepted_eur_boundaries_stay_fixed_while_later_l1_walks_continue(
    name: str,
    accepted_asof: int,
    final_asof: int,
    accepted: list[tuple[int, int, float, float]],
    following: list[tuple[int, int, float, float]],
    pending: tuple[int, int, float, float],
) -> None:
    rows = _cases()[name]
    accepted_payload = _classify(rows, accepted_asof)
    accepted_units = _units(accepted_payload)
    assert accepted_units[:2] == [("walk", *line) for line in accepted]
    _v70_walk(accepted_payload, accepted[0][0], accepted[0][1])

    final_payload = _classify(rows, final_asof)
    assert _units(final_payload) == (
        [("walk", *line) for line in accepted + following]
        + [("boundary_pending", *pending)]
    )
    _v70_walk(final_payload, accepted[0][0], accepted[0][1])
    _assert_exact_source_ownership(final_payload, rows, final_asof)


def test_sep_return_to_the_old_price_box_does_not_revoke_the_accepted_cut() -> None:
    rows = _cases()["eur_sep"]
    through_5251 = _classify(rows, 5251)
    assert not any(
        unit["unit_type"] == "walk" and int(unit["start_seg_idx"]) == 5243
        for unit in through_5251["final_units"]
    )
    through_5252 = _classify(rows, 5252)
    assert _units(through_5252)[:3] == [
        ("walk", 5235, 5237, 1.16054, 1.16352),
        ("walk", 5238, 5242, 1.16352, 1.16202),
        ("walk", 5243, 5251, 1.16202, 1.16355),
    ]
    assert float(next(row for row in rows if row["idx"] == 5252)["low"]) == 1.16091
    _v70_walk(through_5252, 5235, 5237)


def test_incomplete_later_leg_is_a_hard_rejection_not_a_price_box_observation() -> None:
    rows = _cases()["eur_sep"]
    payload = _classify(rows, 5266)
    ranges = {
        (int(unit["start_seg_idx"]), int(unit["end_seg_idx"]))
        for unit in payload["final_units"]
        if unit["unit_type"] == "walk"
    }
    assert (5255, 5261) not in ranges or (5262, 5264) not in ranges
    assert (5255, 5259) in ranges


def test_gold_old_center_touch_is_observation_only_when_completion_hard_gates_pass() -> None:
    rows = _gold()
    payload = _classify(rows, 4767)
    assert _units(payload) == [
        ("walk", 4755, 4759, 4725.91, 4675.3),
        ("walk", 4760, 4764, 4675.3, 4706.55),
        ("boundary_pending", 4765, 4767, 4706.55, 4668.04),
    ]
    unit = _v70_walk(payload, 4755, 4759)
    assert unit["completion_confirmation_witness"]["later_completion"][
        "standalone_selected"
    ] is True
    core = [row for row in rows if 4756 <= row["idx"] <= 4758]
    zd = max(float(row["low"]) for row in core)
    zg = min(float(row["high"]) for row in core)
    decision = next(row for row in rows if row["idx"] == 4767)
    assert (zd, zg) == (4694.15, 4709.89)
    assert float(decision["low"]) <= zg and float(decision["high"]) >= zd


def test_public_production_entry_delivers_the_new_geometry_and_valid_bundle() -> None:
    rows = [row for row in _cases()["eur_sep"] if row["idx"] <= 5252]
    original = deepcopy(rows)
    outcome = production_api.build_authoritative_sidepath_outcome(
        rows, symbol="GENERIC_EUR_REPLAY", base_level="1M", force_full=True,
    )
    level0 = outcome["report"]["levels"][0]["payload"]
    assert _units(level0)[:3] == [
        ("walk", 1, 3, 1.16054, 1.16352),
        ("walk", 4, 8, 1.16352, 1.16202),
        ("walk", 9, 17, 1.16202, 1.16355),
    ]
    _v70_walk(level0, 1, 3)
    assert validate_l0_to_l4_sidepath_bundle(outcome["bundle"])["passed"]
    assert rows == original


def test_public_replay_rebuilds_the_pending_tail_from_the_retained_pair() -> None:
    rows = [row for row in _cases()["eur_dec"] if row["idx"] <= 5994]
    with use_cold_full_initialization(enabled=True):
        outcome = production_api.build_authoritative_sidepath_outcome(
            rows, symbol="GENERIC_DEC_REPLAY", base_level="1M", force_full=True,
        )
    bundle_check = validate_l0_to_l4_sidepath_bundle(outcome["bundle"])
    assert bundle_check["passed"], bundle_check["errors"]
    level0 = outcome["report"]["levels"][0]
    projected = [
        tuple(row["source_root_l0_segment_indices"])
        for row in level0["formal_next_segments"]
    ]
    assert projected == [
        tuple(range(5974, 5977)), tuple(range(5977, 5982)), tuple(range(5982, 5991)),
    ]
    pending = level0["payload"]["final_units"][-1]
    assert (pending["unit_type"], pending["start_seg_idx"], pending["end_seg_idx"]) == (
        "boundary_pending", 18, 21,
    )
    tail = level0["payload"]["whole_priority_diagnostics"]["tail_window_optimization"]
    assert tail["selected_window_edges"] == tail["selected_path_edges"]
    assert audit_final_same_level_walks(level0["payload"])["fail_count"] == 0


def test_requested_completed_prefix_preserves_the_independent_tail_audit() -> None:
    rows = [row for row in _cases()["eur_dec"] if row["idx"] <= 5994]
    prefix = ((5974, 5976), (5977, 5981), (5982, 5990))
    with (
        use_cold_full_initialization(enabled=True),
        use_completion_selection_prefix("L0", prefix),
    ):
        payload = classify_l0_whole_priority(rows, base_level="L0")
        assert audit_final_same_level_walks(payload)["fail_count"] == 0
    assert [(row[1], row[2]) for row in _units(payload) if row[0] == "walk"] == list(prefix)


def test_v70_intermediate_prefix_unresolved_suffix_does_not_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_recursive_engine.pipeline import earlier_extreme_history as history
    from chan_recursive_engine.pipeline import l0_whole_priority as l0

    rows = [row for row in _cases()["eur_dec"] if row["idx"] <= 5994]
    accepted = _classify(rows, 5992)
    with use_cold_full_initialization(enabled=True):
        sel = classify_l0_whole_priority(
            [row for row in rows if int(row["idx"]) <= 5992],
            base_level="L0",
            _emit_completion_frontier=False,
            _v70_selection_only=True,
        )
    locked = sel["all_additions"]
    assert locked, "expected at least one locked V70 addition on eur_dec"

    original_solve = l0._v26_structural_completion_path

    def forced_none_on_prefix(*args, **kwargs):
        if kwargs.get("selection_prefix"):
            return None, {"selected_terminal_kind": ""}
        return original_solve(*args, **kwargs)

    monkeypatch.setattr(l0, "_v26_structural_completion_path", forced_none_on_prefix)
    with history.current_prefix_only(locked), use_cold_full_initialization(enabled=True):
        replayed = classify_l0_whole_priority(
            rows,
            base_level="L0",
            _emit_completion_frontier=False,
            _v70_selection_only=True,
        )
    assert replayed["selected_additions"] == []
    assert accepted["final_walks"]


def test_v70_final_incompatible_retained_pair_falls_back_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_recursive_engine.pipeline import l0_whole_priority as l0

    rows = [row for row in _cases()["eur_dec"] if row["idx"] <= 5994]
    original_solve = l0._v26_structural_completion_path

    def reject_forced_prefix(*args, **kwargs):
        if kwargs.get("selection_prefix"):
            return None, {"selected_terminal_kind": ""}
        return original_solve(*args, **kwargs)

    monkeypatch.setattr(l0, "_v26_structural_completion_path", reject_forced_prefix)
    with use_cold_full_initialization(enabled=True):
        payload = classify_l0_whole_priority(rows, base_level="L0")
    eb = payload["whole_priority_diagnostics"]["tail_window_optimization"][
        "earlier_extreme_boundary"
    ]
    assert eb["retained_count"] == 0
    assert len(eb["dropped_incompatible_retained_pairs"]) >= 1
    assert payload["final_walks"]


def test_v70_incremental_prefix_slices_match_fresh_rebuild() -> None:
    from chan_recursive_engine.pipeline import l0_whole_priority as l0
    from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
    from chan_recursive_engine.pipeline.v70_incremental_prefix import V70PrefixContext

    rows = l0.normalize_source(_cases()["eur_sep"])
    ctx_bsp = L0ThirdBspContext(rows, protect_origin_prefix=True)
    by_idx = {int(r["idx"]): r for r in rows}
    pc = l0._new_v28_endpoint_proof_cache(rows, third_bsp_context=ctx_bsp, segment_by_idx=by_idx)
    raw_full, raw_diag = l0.build_candidates(
        rows, endpoint_policy="legacy_compatible", third_bsp_context=ctx_bsp,
        _apply_reverse_origin_gate=False, _segment_by_idx=by_idx, _v28_proof_cache=pc,
    )
    q0_full, _ = l0._v27_extreme_reverse_filtered_graph(
        rows, raw_full, third_bsp_context=ctx_bsp, segment_by_idx=by_idx, proof_cache=pc,
    )
    qual_full, _, v30w_full = l0._v30_three_seg_strict_successor_qualified_graph(
        rows, raw_full, q0_full, third_bsp_context=ctx_bsp, segment_by_idx=by_idx, proof_cache=pc,
    )
    prefix_ctx = V70PrefixContext(
        domain=rows,
        raw_candidates=raw_full,
        raw_diagnostics=raw_diag,
        q0_candidates=q0_full,
        qualified_candidates=qual_full,
        v30_witnesses=v30w_full,
        v47_boundaries={},
        completed_candidates={},
        completion_confirmations={},
        policy="legacy_compatible",
        protect_origin_prefix=True,
        preserve_non_extreme_front_members=True,
        head_start_filtered=False,
    )
    through = len(rows) - 6
    sub = rows[:through]
    sub_bsp = L0ThirdBspContext(sub, protect_origin_prefix=True)
    sub_by = {int(r["idx"]): r for r in sub}
    sub_pc = l0._new_v28_endpoint_proof_cache(sub, third_bsp_context=sub_bsp, segment_by_idx=sub_by)
    ref_raw, _ = l0.build_candidates(
        sub, endpoint_policy="legacy_compatible", third_bsp_context=sub_bsp,
        _apply_reverse_origin_gate=False, _segment_by_idx=sub_by, _v28_proof_cache=sub_pc,
    )
    ref_q0, _ = l0._v27_extreme_reverse_filtered_graph(
        sub, ref_raw, third_bsp_context=sub_bsp, segment_by_idx=sub_by, proof_cache=sub_pc,
    )
    ref_qual, _, _ = l0._v30_three_seg_strict_successor_qualified_graph(
        sub, ref_raw, ref_q0, third_bsp_context=sub_bsp, segment_by_idx=sub_by, proof_cache=sub_pc,
    )
    got_raw, _ = prefix_ctx.slice_raw_graph(0, through)
    got_q0, got_qual, _ = prefix_ctx.slice_qualification(0, through)
    edges = lambda g: {(s, int(c["end_offset"]), c["direction"]) for s, opts in g.items() for c in opts}
    assert edges(got_raw) == edges(ref_raw)
    assert edges(got_q0) == edges(ref_q0)
    assert edges(got_qual) == edges(ref_qual)


def test_v70_pending_only_migration_preserves_independent_v70_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_recursive_engine.pipeline.frozen_pending_incremental import (
        migrate_successful_bundle_state,
    )
    from chan_recursive_engine.pipeline.same_level_recursive import _revision

    all_rows = _cases()["eur_sep"]
    rows_p1 = [row for row in all_rows if int(row["idx"]) <= 5252]
    rows_p2 = [row for row in all_rows if int(row["idx"]) <= 5253]
    rows_p3 = [row for row in all_rows if int(row["idx"]) <= 5254]

    with use_cold_full_initialization(enabled=True):
        out1 = production_api.build_authoritative_sidepath_outcome(
            rows_p1, symbol="GENERIC_EUR_MIGRATE", base_level="1M", force_full=True,
        )
    bundle1 = out1["bundle"]
    state1 = out1["next_state"]
    assert validate_l0_to_l4_sidepath_bundle(bundle1)["passed"]
    _v70_walk(out1["report"]["levels"][0]["payload"], 1, 3)

    proof = {
        "valid": True,
        "baseline_manifest_revision": str(bundle1["manifest"]["revision"]),
        "baseline_sha256": "sha256:" + ("a" * 64),
        "baseline_bundle_revision": _revision(bundle1),
        "state_revision": str(state1["revision"]),
        "receipt_revision": "sha256:" + ("b" * 64),
    }

    # Fail-closed when V70 independent audit is missing from baseline manifest
    broken_bundle = deepcopy(bundle1)
    for run in broken_bundle["manifest"]["level_runs"]:
        if run.get("level") == "L0":
            for row in (run.get("fallback_after") or {}).get("unit_audits") or []:
                row.pop("earlier_extreme_completion_audit", None)
    broken_proof = {**proof, "baseline_bundle_revision": _revision(broken_bundle)}
    with pytest.raises(RuntimeError, match="pending_only_baseline_v70_independent_audit_invalid"):
        migrate_successful_bundle_state(
            broken_bundle,
            symbol="GENERIC_EUR_MIGRATE",
            base_level="1M",
            algorithm_revision=str(bundle1["manifest"]["algorithm_revision"]),
            frozen_baseline_proof=broken_proof,
            previous_state_revision=str(state1["revision"]),
        )

    # Full Pass 1 -> Pass 2 (migrate + pending_only) -> Pass 3 (pending_only)
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    out2 = production_api.build_authoritative_sidepath_outcome(
        rows_p2,
        symbol="GENERIC_EUR_MIGRATE",
        base_level="1M",
        previous_state=state1,
        force_full=False,
        tail_scope_baseline=bundle1,
        frozen_baseline_proof=proof,
    )
    assert out2["update_mode"] == "pending_only"
    assert validate_l0_to_l4_sidepath_bundle(out2["bundle"])["passed"]
    _v70_walk(out2["report"]["levels"][0]["payload"], 1, 3)

    out3 = production_api.build_authoritative_sidepath_outcome(
        rows_p3,
        symbol="GENERIC_EUR_MIGRATE",
        base_level="1M",
        previous_state=out2["next_state"],
        force_full=False,
    )
    assert out3["update_mode"] == "pending_only"
    assert validate_l0_to_l4_sidepath_bundle(out3["bundle"])["passed"]
    _v70_walk(out3["report"]["levels"][0]["payload"], 1, 3)


