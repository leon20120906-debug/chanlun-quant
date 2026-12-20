"""Standalone native suffix reuse retains exact completion and source guards."""
from contextlib import nullcontext
from contextvars import Context
from copy import deepcopy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline import earlier_extreme_boundary as boundary
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline import v70_incremental_prefix as prefix
from chan_recursive_engine.pipeline.earlier_extreme_history import current_prefix_only
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.search_runtime import use_search_runtime
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def source_and_context(*, mirror=False, build=False):
    fixture = Path(__file__).resolve().parents[2] / "delivery/tests/fixtures/v70_earlier_extreme_real_cases.json"
    rows = deepcopy(json.loads(fixture.read_text())["cases"]["eur_sep"])
    if mirror:
        for row in rows:
            row["p1"], row["p2"] = -row["p1"], -row["p2"]
            row["low"], row["high"] = -row["high"], -row["low"]
            row["direction"] = "down" if row["direction"] == "up" else "up"
            row["dir"] = row["direction"].upper()
    rows = whole.same_level_geometry_rows(whole.normalize_source(rows),
                    base_level="L0", endpoint_policy="legacy_compatible")
    raw, diagnostics, q0, qualified, v30 = {}, {}, {}, {}, {}
    if build:
        bsp = L0ThirdBspContext(rows, protect_origin_prefix=True)
        by_idx = {int(row["idx"]): row for row in rows}
        proof = whole._new_v28_endpoint_proof_cache(rows, third_bsp_context=bsp, segment_by_idx=by_idx)
        raw, diagnostics = whole.build_candidates(rows, endpoint_policy="legacy_compatible",
            third_bsp_context=bsp, _apply_reverse_origin_gate=False,
            _segment_by_idx=by_idx, _v28_proof_cache=proof)
        q0, _ = whole._v27_extreme_reverse_filtered_graph(rows, raw,
            third_bsp_context=bsp, segment_by_idx=by_idx, proof_cache=proof)
        qualified, _, v30 = whole._v30_three_seg_strict_successor_qualified_graph(rows, raw, q0,
            third_bsp_context=bsp, segment_by_idx=by_idx, proof_cache=proof)
    ctx = prefix.V70PrefixContext(domain=rows, raw_candidates=raw,
        raw_diagnostics=diagnostics, q0_candidates=q0, qualified_candidates=qualified,
        v30_witnesses=v30, v47_boundaries={}, completed_candidates={},
        completion_confirmations={}, policy="legacy_compatible", protect_origin_prefix=True,
        preserve_non_extreme_front_members=True, head_start_filtered=False)
    return rows, ctx


@pytest.mark.parametrize("mirror", [False, True])
def test_standalone_native_complete_unit_matches_fresh_build(monkeypatch, mirror):
    native = boundary._source_bound_standalone_prefix
    outputs = []
    for enabled in (False, True):
        rows, ctx = source_and_context(mirror=mirror, build=True)
        monkeypatch.setattr(boundary, "_source_bound_standalone_prefix",
                            native if enabled else lambda rows: nullcontext())
        with (current_prefix_only(()), use_cold_full_initialization(enabled=True),
              prefix.use_v70_prefix_context(ctx, use_frozen_completions=False)):
            if enabled:
                with native(rows[3:18]):
                    assert prefix.v70_full_native_reuse_enabled()
                    assert not prefix.v70_frozen_completions_enabled()
            outputs.append(boundary._standalone_later_completion(rows[:18],
                                 later_start_idx=5238, later_end_idx=5242))
        assert prefix.active_v70_prefix_context() is None
    assert outputs[0] == outputs[1]
    assert outputs[1][0] is not None
    assert outputs[1][0]["completion_confirmation_witness"]["confirmation_channel"] == "immediate_strict_reverse"


@pytest.mark.parametrize("change", ["price", "type", "provenance", "middle_idx", "unconfirmed", "filtered_head", "policy"])
def test_standalone_reuse_rejects_changed_source_or_policy(change):
    rows, ctx = source_and_context()
    suffix = deepcopy(rows[3:18])
    if change == "price":
        suffix[4]["low"] -= 0.00001
    elif change == "type":
        suffix[4]["idx"] = float(suffix[4]["idx"])
    elif change == "provenance":
        suffix[4]["source_root_l0_segment_indices"] = [999999]
    elif change == "middle_idx":
        suffix[4]["idx"] += 1
    elif change == "unconfirmed":
        suffix[4]["is_sure"] = False
    elif change == "filtered_head":
        suffix = deepcopy(rows[:18]); ctx.head_start_filtered = True
    elif change == "policy":
        ctx.allow_single_center_one_sided = False
    with prefix.use_v70_prefix_context(ctx, use_frozen_completions=False):
        with boundary._source_bound_standalone_prefix(suffix):
            assert not prefix.v70_full_native_reuse_enabled()
            assert not prefix.v70_frozen_completions_enabled()


def test_standalone_does_not_change_frozen_or_budgeted_scope():
    rows, ctx = source_and_context()
    suffix = rows[3:18]
    with prefix.use_v70_prefix_context(ctx, use_frozen_completions=True):
        with boundary._source_bound_standalone_prefix(suffix):
            assert not prefix.v70_full_native_reuse_enabled()
            assert prefix.v70_frozen_completions_enabled()
    with (prefix.use_v70_prefix_context(ctx, use_frozen_completions=False),
          use_search_runtime(input_rows=rows, algorithm_revision="source-reuse-guard",
            mode="cold_full", scope_binding={}, budget_seconds=60)):
        with boundary._source_bound_standalone_prefix(suffix):
            assert not prefix.v70_full_native_reuse_enabled()


def test_standalone_initial_gate_is_bound_to_source_and_isolated_context():
    rows, ctx = source_and_context()
    suffix = rows[3:18]
    with prefix.use_v70_prefix_context(ctx, use_frozen_completions=False):
        assert not boundary.standalone_initial_reverse_gate_required(suffix)
        with boundary._source_bound_standalone_prefix(suffix):
            assert boundary.standalone_initial_reverse_gate_required(deepcopy(suffix))
            assert not boundary.standalone_initial_reverse_gate_required(suffix[1:])
            changed = deepcopy(suffix); changed[5]["p2"] += 0.00001
            assert not boundary.standalone_initial_reverse_gate_required(changed)
            assert not Context().run(boundary.standalone_initial_reverse_gate_required, suffix)
        assert not boundary.standalone_initial_reverse_gate_required(suffix)


@pytest.mark.parametrize("name", ["classify_l0_whole_priority", "_solve_whole_priority_rows",
    "build_candidates", "_v27_extreme_reverse_filtered_graph", "_v30_three_seg_strict_successor_qualified_graph"])
def test_standalone_custom_native_function_falls_back(monkeypatch, name):
    rows, ctx = source_and_context()
    monkeypatch.setattr(whole, name, lambda *args, **kwargs: None)
    with prefix.use_v70_prefix_context(ctx, use_frozen_completions=False):
        with boundary._source_bound_standalone_prefix(rows[3:18]):
            assert not prefix.v70_full_native_reuse_enabled()
