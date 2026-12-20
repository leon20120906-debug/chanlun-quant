"""Exact native prefix completion reuse, including observable memo/sink state."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from chan_recursive_engine.pipeline import confirmed_reverse_bsp_boundary as boundary
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import (
    classifier_candidate_graph_cache_active,
)


def real_rows(*, mirror=False):
    fixture = Path(__file__).resolve().parents[2] / "delivery" / "tests" / "test_confirmed_reverse_bsp_boundary.py"
    return runpy.run_path(str(fixture))["_rows"](mirror=mirror)


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("cold", [False, True])
def test_native_prefix_reuse_preserves_graphs_witnesses_terminal_memo_and_boundaries(monkeypatch, mirror, cold):
    # This is the real 19-row V68 cut regression, with an up/down mirror.
    # Run the native full-prefix selection with exactly the same arguments;
    # the reference disables only the private memo, not any business rule.
    rows = real_rows(mirror=mirror)
    native_get = boundary.prefix_replay_graph_cache
    native_complete = whole._v27_completed_candidate_graph
    native_cached = whole._cached_v27_completed_candidate_graph
    native_clear = boundary.PrefixReplayGraphCache.clear
    outcomes, all_records, call_counts, stats = [], [], [], []
    for enabled in (False, True):
        records, calls = [], []

        def count_complete(*args, **kwargs):
            calls.append(1)
            return native_complete(*args, **kwargs)

        def record_cached(*args, **kwargs):
            assert not classifier_candidate_graph_cache_active()
            result = native_cached(*args, **kwargs)
            records.append(deepcopy({
                "stage": kwargs["cache_stage"],
                "result": result,
                "terminal_memo_after": kwargs.get("terminal_memo"),
                "member_boundaries_after": kwargs.get("member_overlap_boundary_sink"),
            }))
            return result

        def record_clear(cache):
            stats.append(dict(cache.stats))
            native_clear(cache)

        monkeypatch.setattr(boundary, "prefix_replay_graph_cache", native_get if enabled else lambda: None)
        monkeypatch.setattr(whole, "_v27_completed_candidate_graph", count_complete)
        monkeypatch.setattr(whole, "_cached_v27_completed_candidate_graph", record_cached)
        monkeypatch.setattr(boundary.PrefixReplayGraphCache, "clear", record_clear)
        outcomes.append(boundary._selected_at_event_with_endpoint_policy(rows, "L0", (), cold, True))
        all_records.append(records)
        call_counts.append(len(calls))
    assert outcomes[0] == outcomes[1]
    assert all_records[0] == all_records[1]
    assert call_counts[1] < call_counts[0]
    assert stats[-1]["hits"] > 0
    assert boundary.prefix_replay_graph_cache() is None
    assert not classifier_candidate_graph_cache_active()


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("case", ["shifted_head", "unconfirmed_tail", "fixed_anchor", "non_cold"])
def test_raw_retention_keeps_head_tail_and_cold_scope_contract(monkeypatch, mirror, case):
    rows = real_rows(mirror=mirror)
    anchor, cold = (), True
    if case == "shifted_head":
        rows = rows[1:]
    elif case == "unconfirmed_tail":
        for row in rows[-3:]:
            row["is_sure"] = False
    elif case == "fixed_anchor":
        anchor = (1, 3)
    elif case == "non_cold":
        cold = False
    native_get = boundary.prefix_replay_graph_cache
    native_initial = whole._initial_raw_candidate_reuse_scope_allowed
    outcomes, eligibility = [], []
    for enabled in (False, True):
        checks = []
        def check(**kwargs):
            answer = native_initial(**kwargs)
            checks.append(answer)
            return answer
        monkeypatch.setattr(boundary, "prefix_replay_graph_cache", native_get if enabled else lambda: None)
        monkeypatch.setattr(whole, "_initial_raw_candidate_reuse_scope_allowed", check)
        outcomes.append(boundary._selected_at_event_with_endpoint_policy(rows, "L0", anchor, cold, True))
        eligibility.append(checks)
    assert outcomes[0] == outcomes[1]
    assert not any(eligibility[0])
    if case in {"fixed_anchor", "non_cold"}:
        assert not any(eligibility[1])
    else:
        assert any(eligibility[1])
