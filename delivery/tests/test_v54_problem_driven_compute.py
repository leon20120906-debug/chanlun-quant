from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chan_recursive_engine.pipeline import local_quality_selection as quality
from chan_recursive_engine.pipeline import joint_endpoint_selection as joint_selection
from chan_recursive_engine.pipeline import postfilter_recursive as postfilter
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline import v26_tail_scope
from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import (
    classifier_candidate_graph_cache_snapshot,
    use_classifier_candidate_graph_cache,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


def _good_metrics() -> dict[str, bool]:
    return {
        "all_hard_clean": True,
        "all_unit_root_exact_once": True,
        "all_formal_projection_root_exact": True,
        "chain_links_exact": True,
        "chain_geometry_exact": True,
    }


def _entry(level: str, rows: list[dict], formal: list[dict], end: int = 3) -> dict:
    return {
        "level": level,
        "next_level": f"L{int(level[1:]) + 1}",
        "payload": {
            "segments": rows,
            "final_units": [
                {
                    "unit_type": "walk",
                    "completion_state": "complete",
                    "start_seg_idx": 1,
                    "end_seg_idx": end,
                }
            ],
        },
        "formal_next_segments": formal,
    }


def test_no_endpoint_problem_skips_all_frontier_reclassification(monkeypatch):
    baseline = {"symbol": "S", "levels": [], "blocked": False, "status": "complete"}
    monkeypatch.setattr(quality, "joint_cold_full_selection_allowed", lambda *_: True)
    monkeypatch.setattr(
        quality, "diagnose_endpoint_quality", lambda *_: {"records": []}
    )

    def state_without_frontier(result, frontiers, *, baseline):
        assert frontiers == {}
        return quality._State(
            state_id="baseline",
            levels=[],
            frontiers={},
            overrides={},
            metrics=_good_metrics(),
            lineage=[],
            is_baseline=baseline,
        )

    monkeypatch.setattr(quality, "_state", state_without_frontier)
    monkeypatch.setattr(
        quality,
        "_replay_frontier",
        lambda *_: (_ for _ in ()).throw(AssertionError("frontier replayed")),
    )
    monkeypatch.setattr(
        quality,
        "_classify_recursive_level",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("classifier called")
        ),
    )

    result = quality.refine_local_endpoint_quality(
        [{"idx": 1}], baseline=baseline, symbol="S", max_level=1
    )

    execution = result["quality_selection"]["problem_driven_execution"]
    assert result["quality_selection"]["status"] == "baseline_retained"
    assert result["quality_selection"]["reason"] == "no_quality_problems"
    assert execution["initial_scope_count"] == 0
    assert execution["baseline_frontier_classifier_calls"] == 0
    assert execution["candidate_classifier_calls"] == 0
    assert execution["no_problem_reclassification_skipped"] is True
    assert execution["candidate_graph_cache"]["graph_rebuild_misses"] == 0


def test_bound_baseline_frontier_is_reused_without_replay(monkeypatch):
    rows = [{"idx": 1}, {"idx": 2}, {"idx": 3}]
    entry = _entry("L1", rows, [], 3)
    frontier = {
        "selected_path": [
            {"start_seg_idx": 1, "end_seg_idx": 3, "is_walk": True}
        ]
    }
    result = {
        "levels": [entry],
        "_quality_frontiers": {
            "L1": {
                "status": "bound",
                "input_revision": quality._revision(rows),
                "selected_prefix": [[1, 3]],
                "frontier": frontier,
            }
        },
    }
    monkeypatch.setattr(
        quality,
        "_replay_frontier",
        lambda *_: (_ for _ in ()).throw(AssertionError("frontier replayed")),
    )

    captured, evidence = quality._frontiers_for_levels(result, "S", {"L1"})

    assert captured == {"L1": frontier}
    assert evidence == [
        {"level": "L1", "source": "baseline_classifier_capture", "classifier_calls": 0}
    ]


def test_candidate_rebuild_starts_at_problem_level_and_reuses_equal_upper_projection(
    monkeypatch,
):
    l1_rows = [{"idx": value} for value in range(1, 6)]
    l2_rows = [{"idx": 1, "source_root_l0_segment_indices": [1, 2, 3]}]
    l3_rows = [{"idx": 1, "source_root_l0_segment_indices": [1, 2, 3]}]
    levels = [
        _entry("L0", [{"idx": 1}], l1_rows),
        _entry("L1", l1_rows, l2_rows),
        _entry("L2", l2_rows, l3_rows),
    ]
    incumbent = {
        "symbol": "S",
        "levels": levels,
        "formal_outputs": [{}, {}, {}],
        "pending_diagnostics": [{}, {}, {}],
        "level_reports": [{}, {}, {}],
        "blocked": False,
    }
    incumbent_state = quality._State(
        state_id="incumbent",
        levels=levels,
        frontiers={"L1": {"selected_path": []}, "L2": {"selected_path": []}},
        overrides={},
        metrics=_good_metrics(),
        lineage=[],
    )
    candidate_result = {
        **incumbent,
        "levels": [levels[0], _entry("L1", l1_rows, l2_rows, end=5), levels[2]],
        "native_levels": levels,
        "_quality_frontiers": {},
        "_suffix_execution": {
            "classifier_calls": ["L1"],
            "rebuilt_levels": ["L1"],
            "reused_upper_levels": ["L2"],
            "target_reached": True,
        },
    }
    monkeypatch.setattr(
        quality, "_classify_postfilter_suffix", lambda *_args, **_kwargs: candidate_result
    )
    metric_calls = []

    def audited_metrics(levels):
        metric_calls.append(levels)
        return _good_metrics()

    monkeypatch.setattr(quality, "_chain_metrics", audited_metrics)

    candidate, report, _frontiers = quality._materialize(
        [{"idx": 1}],
        incumbent,
        incumbent_state,
        symbol="S",
        max_level=3,
        changed_level="L1",
        proposal=((1, 5),),
    )

    assert candidate is not None
    assert candidate["levels"][0] == levels[0]
    assert candidate["levels"][2] == levels[2]
    assert report["rebuilt_levels"] == ["L1"]
    assert report["reused_lower_levels"] == ["L0"]
    assert report["reused_upper_levels"] == ["L2"]
    assert report["full_chain_reclassification"] is False
    state = quality._state(candidate, _frontiers, baseline=False)
    assert state.metrics == _good_metrics()
    assert len(metric_calls) == 1
    assert quality._full_chain_reclassified(incumbent, ["L0", "L1", "L2"]) is True
    assert quality._full_chain_reclassified(incumbent, ["L1", "L2"]) is False


def test_typed_suffix_repair_can_activate_a_new_upper_level(monkeypatch):
    l0_rows = [{"idx": 1}]
    l1_rows = [{"idx": value} for value in range(1, 4)]
    l2_rows = [{"idx": 1}]
    l0 = _entry("L0", l0_rows, l1_rows)
    old_l1 = _entry("L1", l1_rows, [])
    incumbent = {
        "levels": [l0, old_l1],
        "native_levels": [l0, old_l1],
        "level_reports": [{}, {}],
        "formal_outputs": [
            {"eligible": True, "segment_count": len(l1_rows), "formal_level": "L1"},
            {"eligible": True, "segment_count": 0, "formal_level": "L2"},
        ],
        "pending_diagnostics": [{"units": []}, {"units": []}],
        "_quality_frontiers": {},
    }
    repaired_l1 = _entry("L1", l1_rows, l2_rows)
    repaired_l1["hard_clean"] = True
    native_bad = _entry("L1", l1_rows, [])
    native_bad["hard_clean"] = False
    new_l2 = _entry("L2", l2_rows, [])
    new_l2["hard_clean"] = True
    calls: list[str] = []

    monkeypatch.setattr(postfilter, "_validate_physical_l0_input", lambda *_: None)
    monkeypatch.setattr(postfilter, "canonicalize_root_l0_segments", lambda *_: l0_rows)
    monkeypatch.setattr(
        postfilter,
        "_entry_assessment",
        lambda entry: {"hard_clean": bool(entry.get("hard_clean", True))},
    )

    def classify(_rows, *, symbol, level_name):
        calls.append(level_name)
        return native_bad if level_name == "L1" else new_l2

    def repair(*_args, **kwargs):
        assert kwargs["level_name"] == "L1"
        return repaired_l1, {"triggered": True, "selected": True, "reason": "typed"}

    monkeypatch.setattr(postfilter, "_classify_recursive_level", classify)
    monkeypatch.setattr(postfilter, "_repair_level", repair)

    result = postfilter._classify_postfilter_suffix(
        l0_rows,
        incumbent=incumbent,
        symbol="S",
        max_level=3,
        changed_level="L1",
        selection_prefix=((1, 3),),
    )

    assert result["status"] == "complete"
    assert calls == ["L1", "L2"]
    assert [entry["level"] for entry in result["levels"]] == ["L0", "L1", "L2"]
    assert result["level_reports"][1]["repair"]["selected"] is True
    assert result["_suffix_execution"]["target_reached"] is True


def test_typed_suffix_preserves_direct_lower_refinement(monkeypatch):
    l0_rows = [{"idx": 1}]
    l1_rows = [{"idx": value} for value in range(1, 4)]
    l2_rows = [{"idx": 1}]
    l0 = _entry("L0", l0_rows, l1_rows)
    l0["hard_clean"] = True
    old_l1 = _entry("L1", l1_rows, [])
    old_l1["hard_clean"] = True
    incumbent = {
        "levels": [l0, old_l1],
        "native_levels": [l0, old_l1],
        "level_reports": [{}, {}],
        "formal_outputs": [
            {"eligible": True, "segment_count": len(l1_rows), "formal_level": "L1"},
            {"eligible": True, "segment_count": 0, "formal_level": "L2"},
        ],
        "pending_diagnostics": [{"units": []}, {"units": []}],
        "_quality_frontiers": {},
    }
    native_bad = _entry("L1", l1_rows, [])
    native_bad["hard_clean"] = False
    recovered_child = _entry("L0", l0_rows, l1_rows)
    recovered_child["hard_clean"] = True
    recovered_child["reselected"] = True
    recovered_parent = _entry("L1", l1_rows, l2_rows)
    recovered_parent["hard_clean"] = True
    direct_lower_called: list[bool] = []

    monkeypatch.setattr(postfilter, "_validate_physical_l0_input", lambda *_: None)
    monkeypatch.setattr(postfilter, "canonicalize_root_l0_segments", lambda *_: l0_rows)
    monkeypatch.setattr(
        postfilter,
        "_entry_assessment",
        lambda entry: {"hard_clean": bool(entry.get("hard_clean", True))},
    )
    monkeypatch.setattr(postfilter, "_classify_recursive_level", lambda *_a, **_k: native_bad)
    monkeypatch.setattr(
        postfilter,
        "_repair_level",
        lambda *_a, **_k: (
            None,
            {
                "reason": "no_current_graph_local_alternative_repairs_hard_failure",
                "rebuilt_scope_plan": {"all_failures_searchable": True},
            },
        ),
    )

    def direct_lower(*_args, **_kwargs):
        direct_lower_called.append(True)
        return (
            {"child": recovered_child, "parent": recovered_parent},
            {"triggered": True, "selected": True, "repair_selected": True},
        )

    monkeypatch.setattr(
        postfilter, "_try_direct_lower_completed_block_refinement", direct_lower
    )

    result = postfilter._classify_postfilter_suffix(
        l0_rows,
        incumbent=incumbent,
        symbol="S",
        max_level=2,
        changed_level="L1",
        selection_prefix=((1, 3),),
    )

    assert direct_lower_called == [True]
    assert result["status"] == "complete"
    assert result["levels"][0].get("reselected") is True
    assert result["level_reports"][1][
        "direct_lower_completed_block_refinement"
    ]["selected"] is True


def test_prepared_completion_cache_is_source_bound_fresh_and_audit_bypassed(
    monkeypatch,
):
    rows = [
        {
            "idx": 1,
            "p1": 1.0,
            "p2": 2.0,
            "low": 1.0,
            "high": 2.0,
            "direction": "up",
            "is_sure": True,
        }
    ]
    source_witness = {"nested": {"state": "fresh"}}
    rows[0]["witness"] = source_witness
    by_idx = {1: rows[0]}
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    proof = whole._new_v28_endpoint_proof_cache(
        rows, third_bsp_context=context, segment_by_idx=by_idx
    )
    calls: list[int] = []
    terminal_memo: dict[int, bool] = {}

    def terminal_allowed(start: int) -> bool:
        terminal_memo[int(start)] = True
        return True

    def compute(_domain, _graph, **kwargs):
        calls.append(len(calls) + 1)
        kwargs["terminal_pending_allowed"](0)
        sink = kwargs["member_overlap_boundary_sink"]
        sink.clear()
        shared_witness = _domain[0]["witness"]
        sink[(0, 1)] = {"call": calls[-1], "witness": shared_witness}
        return (
            {
                0: [
                    {
                        "start_offset": 0,
                        "end_offset": 0,
                        "direction": "up",
                        "witness": shared_witness,
                    }
                ]
            },
            {
                (0, 1): {
                    "confirmation_channel": "test",
                    "witness": shared_witness,
                }
            },
        )

    monkeypatch.setattr(whole, "_v27_completed_candidate_graph", compute)
    common = {
        "cache_allowed": True,
        "cache_stage": "test",
        "allow_terminal_pending_reverse_confirmation": True,
        "terminal_physical_end_offset": 0,
        "terminal_pending_allowed": terminal_allowed,
        "terminal_memo": terminal_memo,
        "third_bsp_context": context,
        "segment_by_idx": by_idx,
        "proof_cache": proof,
    }
    first_sink: dict = {}
    second_sink: dict = {(9, 9): {"stale": True}}
    with use_classifier_candidate_graph_cache(binding="test", metadata={}):
        first = whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            terminal_context={"physical_rows": rows, "mode": "a"},
            member_overlap_boundary_sink=first_sink,
            **common,
        )
        assert first[0][0][0]["witness"] is not first[1][(0, 1)]["witness"]
        assert first[0][0][0]["witness"] is not first_sink[(0, 1)]["witness"]
        assert first[1][(0, 1)]["witness"] is not first_sink[(0, 1)]["witness"]
        first[0][0][0]["direction"] = "mutated"
        first[0][0][0]["witness"]["nested"]["state"] = "completed-mutated"
        first[1][(0, 1)]["witness"]["nested"]["state"] = (
            "confirmation-mutated"
        )
        first_sink[(0, 1)]["call"] = 999
        first_sink[(0, 1)]["witness"]["nested"]["state"] = "sink-mutated"
        assert source_witness["nested"]["state"] == "fresh"
        source_witness["nested"]["state"] = "input-mutated"
        assert first[0][0][0]["witness"]["nested"]["state"] == "completed-mutated"
        assert first[1][(0, 1)]["witness"]["nested"]["state"] == (
            "confirmation-mutated"
        )
        assert first_sink[(0, 1)]["witness"]["nested"]["state"] == "sink-mutated"
        source_witness["nested"]["state"] = "fresh"
        terminal_memo.clear()
        second = whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            terminal_context={"physical_rows": rows, "mode": "a"},
            member_overlap_boundary_sink=second_sink,
            **common,
        )
        assert calls == [1]
        assert second[0][0][0]["direction"] == "up"
        assert second[0][0][0]["witness"]["nested"]["state"] == "fresh"
        assert second[1][(0, 1)]["witness"]["nested"]["state"] == "fresh"
        assert second_sink[(0, 1)]["call"] == 1
        assert second_sink[(0, 1)]["witness"]["nested"]["state"] == "fresh"
        assert second[0][0][0]["witness"] is not second[1][(0, 1)]["witness"]
        assert second[0][0][0]["witness"] is not second_sink[(0, 1)]["witness"]
        assert second[1][(0, 1)]["witness"] is not second_sink[(0, 1)]["witness"]
        assert terminal_memo == {0: True}
        snapshot_after_hit = classifier_candidate_graph_cache_snapshot()
        assert snapshot_after_hit["namespace_stats"][
            "v27_completed_candidate_graph"
        ]["hits"] == 1

        terminal_memo.clear()
        whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            strict_confirmation_graph={},
            terminal_context={"physical_rows": rows, "mode": "a"},
            member_overlap_boundary_sink={},
            **common,
        )
        assert calls == [1, 2]
        terminal_memo.clear()
        whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            raw_structure_graph={},
            terminal_context={"physical_rows": rows, "mode": "a"},
            member_overlap_boundary_sink={},
            **common,
        )
        assert calls == [1, 2, 3]
        terminal_memo.clear()
        whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            terminal_context={"physical_rows": rows, "mode": "changed"},
            member_overlap_boundary_sink={},
            **common,
        )
        assert calls == [1, 2, 3, 4]
        terminal_memo.clear()
        fallback_sink: dict = {}
        fallback = whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            terminal_context={"physical_rows": rows, "mode": object()},
            member_overlap_boundary_sink=fallback_sink,
            **common,
        )
        assert calls == [1, 2, 3, 4, 5]
        assert fallback[0][0][0]["witness"] is not fallback[1][(0, 1)]["witness"]
        assert fallback[0][0][0]["witness"] is not fallback_sink[(0, 1)]["witness"]
        fallback[0][0][0]["witness"]["nested"]["state"] = "fallback-mutated"
        assert fallback[1][(0, 1)]["witness"]["nested"]["state"] == "fresh"
        assert fallback_sink[(0, 1)]["witness"]["nested"]["state"] == "fresh"
        assert source_witness["nested"]["state"] == "fresh"
        hits_before_audit = classifier_candidate_graph_cache_snapshot()[
            "namespace_stats"
        ]["v27_completed_candidate_graph"]["hits"]
        terminal_memo.clear()
        bypass_sink: dict = {}
        bypass = whole._cached_v27_completed_candidate_graph(
            rows,
            {0: [{"start_offset": 0, "end_offset": 0, "direction": "up"}]},
            terminal_context={"physical_rows": rows, "mode": "a"},
            member_overlap_boundary_sink=bypass_sink,
            **{**common, "cache_allowed": False},
        )
        assert calls == [1, 2, 3, 4, 5, 6]
        assert bypass[0][0][0]["witness"] is source_witness
        assert bypass[1][(0, 1)]["witness"] is source_witness
        assert bypass_sink[(0, 1)]["witness"] is source_witness
        assert classifier_candidate_graph_cache_snapshot()["namespace_stats"][
            "v27_completed_candidate_graph"
        ]["hits"] == hits_before_audit


def test_qualification_graph_reuse_is_cold_only_complete_and_isolated(monkeypatch):
    fixture = (
        Path(__file__).parent
        / "fixtures"
        / "same_level_l1_minor_endpoint_regression.json"
    )
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"][:12]
    original_qualifier = whole._v30_three_seg_strict_successor_qualified_graph
    original_copy = whole._independent_v30_qualification_result
    qualifier_calls = []
    copy_calls = []

    def observed_qualifier(*args, **kwargs):
        result = original_qualifier(*args, **kwargs)
        qualifier_calls.append((args, kwargs, result))
        return result

    def observed_copy(result):
        copied = original_copy(result)
        copy_calls.append((result, copied))
        return copied

    monkeypatch.setattr(
        whole,
        "_v30_three_seg_strict_successor_qualified_graph",
        observed_qualifier,
    )
    monkeypatch.setattr(
        whole,
        "_independent_v30_qualification_result",
        observed_copy,
    )

    with use_cold_full_initialization(enabled=True):
        whole.classify_l0_whole_priority(rows, symbol="QUALIFICATION", base_level="L1")

    assert len(qualifier_calls) == 2
    assert len(copy_calls) == 1
    natural, reused = copy_calls[0]
    tail_args, tail_kwargs, observed_natural = qualifier_calls[-1]
    assert observed_natural is natural
    expected_second_call = original_qualifier(*tail_args, **tail_kwargs)
    assert reused == expected_second_call
    assert reused is not natural
    assert reused[0] is not natural[0]
    assert reused[1] is not natural[1]
    assert reused[2] is not natural[2]
    first_start = next(iter(reused[0]))
    natural_candidate = natural[0][first_start][0]
    reused_candidate = reused[0][first_start][0]
    expected_candidate = expected_second_call[0][first_start][0]
    assert reused_candidate is not natural_candidate
    assert reused_candidate["segment_indices"] is natural_candidate["segment_indices"]
    assert expected_candidate["segment_indices"] is natural_candidate["segment_indices"]
    reused[0][first_start][0]["direction"] = "mutated"
    assert natural[0][first_start][0]["direction"] != "mutated"
    first_witness = next(iter(reused[2]))
    witness_start, witness_end = first_witness
    natural_witness_candidate = next(
        candidate
        for candidate in natural[0][witness_start]
        if int(candidate["end_offset"]) + 1 == witness_end
    )
    reused_witness_candidate = next(
        candidate
        for candidate in reused[0][witness_start]
        if int(candidate["end_offset"]) + 1 == witness_end
    )
    expected_witness_candidate = next(
        candidate
        for candidate in expected_second_call[0][witness_start]
        if int(candidate["end_offset"]) + 1 == witness_end
    )
    witness_field = "three_seg_strict_successor_qualification_witness"
    assert reused_witness_candidate[witness_field] is not reused[2][first_witness]
    assert expected_witness_candidate[witness_field] is not expected_second_call[2][
        first_witness
    ]
    assert (
        reused_witness_candidate[witness_field]["completion_chain_steps"]
        is reused[2][first_witness]["completion_chain_steps"]
    )
    assert (
        expected_witness_candidate[witness_field]["completion_chain_steps"]
        is expected_second_call[2][first_witness]["completion_chain_steps"]
    )
    assert (
        reused[2][first_witness]["completion_chain_steps"]
        is not natural[2][first_witness]["completion_chain_steps"]
    )
    reused[2][first_witness]["mutated"] = True
    assert "mutated" not in natural[2][first_witness]

    def classify_with_scope(scope):
        qualifier_start = len(qualifier_calls)
        copy_start = len(copy_calls)
        monkeypatch.setattr(
            v26_tail_scope,
            "resolve_tail_scope",
            lambda *_args, **_kwargs: deepcopy(scope),
        )
        monkeypatch.setattr(
            joint_selection,
            "joint_cold_full_selection_allowed",
            lambda *_args, **_kwargs: True,
        )
        whole.classify_l0_whole_priority(
            rows, symbol="QUALIFICATION", base_level="L1"
        )
        return (
            len(qualifier_calls) - qualifier_start,
            len(copy_calls) - copy_start,
        )

    scope_fields = {
        "status": "new_level",
        "fixed_prefix_edges": [],
        "fixed_historical_prefix_units": [],
        "baseline_window_edges": [],
        "retained_source_edges": [],
        "errors": [],
    }
    rule_change_scope = {
        **scope_fields,
        "scope_evidence": {
            "rule_change_rebaseline": True,
            "all_current_source": True,
            "old_partition_reused": False,
            "source_closure": True,
            "input_prefix_unchanged": True,
            "expanded_for_higher_target_sources": False,
            "retained_source_edge_count": 0,
            "baseline_dependency_unit_count": 0,
            "window_count_basis": "full_current_source_after_rule_change",
            "scope_revision": "scope",
            "baseline_manifest_revision": "manifest",
            "baseline_algorithm_revision": "algorithm",
        },
    }
    assert classify_with_scope(rule_change_scope) == (3, 0)

    retained_scope = {
        **scope_fields,
        "retained_source_edges": [{"invalid": True}],
        "scope_evidence": {
            "cold_full_initialization": True,
            "new_level": True,
            "source_closure": True,
        },
    }
    assert classify_with_scope(retained_scope) == (3, 0)
