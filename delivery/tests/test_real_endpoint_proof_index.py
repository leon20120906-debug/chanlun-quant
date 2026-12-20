from __future__ import annotations

from copy import deepcopy
from time import sleep
from unittest.mock import patch

import pytest

from chan_recursive_engine.pipeline import real_endpoint_selection as endpoint
from chan_recursive_engine.pipeline import search_runtime as runtime_module
from chan_recursive_engine.pipeline.search_runtime import (
    RuntimeBudgetIncomplete,
    current_search_runtime,
    use_search_runtime,
)


def _rows() -> list[dict]:
    return [
        {"idx": 1, "p1": 1.0, "p2": 2.0, "low": 1.0, "high": 2.0},
        {"idx": 2, "p1": 2.0, "p2": 1.5, "low": 1.5, "high": 2.0},
        {"idx": 3, "p1": 1.5, "p2": 3.0, "low": 1.5, "high": 3.0},
    ]


def _frontier() -> dict:
    edge = {"start_seg_idx": 1, "end_seg_idx": 3, "direction": "up"}
    return {
        "base_level": "L0",
        "domain_start_seg_idx": 1,
        "domain_end_seg_idx": 3,
        "completed_edges": [edge],
        "selected_path": [{**edge, "is_walk": True}],
    }


def _scope():
    return endpoint.use_endpoint_proof_index(
        input_revision="input-r1",
        frontier_revision="frontier-r1",
        rule_version="v53",
        endpoint_policy="legacy_compatible",
        scope_revision="cold-full-r1",
    )


def _branching_case() -> tuple[list[dict], dict]:
    edges = [
        {"start_seg_idx": 1, "end_seg_idx": 6, "direction": "up"},
        {"start_seg_idx": 1, "end_seg_idx": 3, "direction": "up"},
        {"start_seg_idx": 4, "end_seg_idx": 4, "direction": "down"},
        {"start_seg_idx": 5, "end_seg_idx": 6, "direction": "up"},
        {"start_seg_idx": 1, "end_seg_idx": 2, "direction": "up"},
        {"start_seg_idx": 3, "end_seg_idx": 3, "direction": "down"},
        {"start_seg_idx": 4, "end_seg_idx": 6, "direction": "up"},
        {"start_seg_idx": 1, "end_seg_idx": 1, "direction": "up"},
        {"start_seg_idx": 2, "end_seg_idx": 6, "direction": "down"},
    ]
    rows = [
        {"idx": idx, "p1": float(idx), "p2": float(idx + 1), "low": 0.0, "high": 10.0}
        for idx in range(1, 7)
    ]
    return rows, {
        "base_level": "L0",
        "domain_start_seg_idx": 1,
        "domain_end_seg_idx": 6,
        "completed_edges": edges,
        "selected_path": [{**edges[0], "is_walk": True}],
    }


def _fake_frontier_proofs(_rows, frontier):
    proofs = []
    by_id = {}
    for raw in frontier["completed_edges"]:
        edge = endpoint._edge(raw)
        proof = {
            "edge": edge,
            "strict_same_level": True,
            "strict_full_source": True,
            "rejection_reasons": [],
        }
        proofs.append(proof)
        by_id[endpoint._edge_id(edge)] = proof
    return proofs, by_id


def _runtime_kwargs(root, rows):
    return {
        "input_rows": rows,
        "algorithm_revision": "v53-local-dfs-test",
        "mode": "cold_full",
        "scope_binding": {"scope_revision": "local-dfs-scope"},
        "budget_seconds": 30.0,
        "checkpoint_root": root,
    }


def _enumerate(rows, frontier, **overrides):
    options = {
        "focus_interval": [1, 6],
        "proof_mode": "full_source",
        "max_paths": 32,
        "node_cap": 100,
        "timeout_seconds": 1.0,
    }
    options.update(overrides)
    return endpoint.enumerate_strict_local_paths(rows, frontier, **options)


def test_bound_proof_index_reuses_both_modes_without_changing_results(monkeypatch) -> None:
    calls = 0
    original = endpoint.prove_edge_real_endpoints

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(endpoint, "prove_edge_real_endpoints", counted)
    rows, frontier = _rows(), _frontier()
    with _scope():
        full = endpoint.analyze_strict_endpoint_graph(rows, frontier, proof_mode="full_source")
        same = endpoint.analyze_strict_endpoint_graph(rows, frontier, proof_mode="same_level")
        again = endpoint.analyze_strict_endpoint_graph(rows, frontier, proof_mode="full_source")
        diagnostics = endpoint.endpoint_proof_index_diagnostics()

    assert calls == 1
    assert same["strict_path_exists"] is True
    assert again["edge_proofs"][0]["strict_full_source"] is True
    assert again == full
    assert diagnostics is not None
    assert diagnostics["miss_count"] == 1
    assert diagnostics["hit_count"] == 2
    assert diagnostics["proof_build_count"] == 1
    assert diagnostics["proof_edge_count"] == 1


def test_actual_content_revision_rejects_stale_declared_identity(monkeypatch) -> None:
    calls = 0
    original = endpoint.prove_edge_real_endpoints

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(endpoint, "prove_edge_real_endpoints", counted)
    rows, frontier = _rows(), _frontier()
    changed = deepcopy(rows)
    changed[-1]["p2"] = 4.0
    changed[-1]["high"] = 4.0
    with _scope():
        endpoint.analyze_strict_endpoint_graph(rows, frontier, proof_mode="full_source")
        endpoint.analyze_strict_endpoint_graph(changed, frontier, proof_mode="full_source")
        diagnostics = endpoint.endpoint_proof_index_diagnostics()

    assert calls == 2
    assert diagnostics is not None
    assert diagnostics["miss_count"] == 2
    assert diagnostics["cache_entry_count"] == 2


def test_enumeration_deadline_includes_proof_index_and_graph() -> None:
    rows, frontier = _rows(), _frontier()
    original = endpoint._frontier_proofs

    def slow_proof_index(*args, **kwargs):
        sleep(0.05)
        return original(*args, **kwargs)

    with patch.object(endpoint, "_frontier_proofs", side_effect=slow_proof_index):
        result = endpoint.enumerate_strict_local_paths(
            rows,
            frontier,
            focus_interval=[1, 3],
            proof_mode="full_source",
            timeout_seconds=0.001,
        )

    assert result["status"] == "incomplete"
    assert result["reason"] == "endpoint_enumeration_time_budget_exhausted"
    assert result["enumeration"]["time_budget_exhausted"] is True
    assert result["enumeration"]["deadline_includes_proof_index_and_graph"] is True
    assert result["enumeration"]["timings_seconds"]["proof_index"] >= 0.03


def test_proof_index_requires_all_search_identities() -> None:
    with pytest.raises(ValueError, match="endpoint_proof_index_identity_missing:scope_revision"):
        with endpoint.use_endpoint_proof_index(
            input_revision="input-r1",
            frontier_revision="frontier-r1",
            rule_version="v53",
            endpoint_policy="legacy_compatible",
            scope_revision="",
        ):
            pass


def test_search_runtime_budget_incomplete_propagates_from_endpoint_work() -> None:
    with pytest.raises(RuntimeBudgetIncomplete) as caught:
        with use_search_runtime(
            input_rows=_rows(),
            algorithm_revision="algorithm-r1",
            mode="cold_full",
            scope_binding={"scope_revision": "cold-full-r1"},
            budget_seconds=10.0,
        ) as runtime:
            runtime.deadline = runtime.started - 1.0
            endpoint.analyze_strict_endpoint_graph(
                _rows(), _frontier(), proof_mode="full_source"
            )

    assert caught.value.failure_class == "timeout_or_budget"
    assert caught.value.search_status == "incomplete"
    assert caught.value.stage.startswith("endpoint_")


def test_runtime_persists_completed_prepare_before_local_pause(tmp_path, monkeypatch):
    rows, frontier = _branching_case()
    clock = [0.0]
    proof_calls = 0

    def slow_prepare(*args, **kwargs):
        nonlocal proof_calls
        proof_calls += 1
        result = _fake_frontier_proofs(*args, **kwargs)
        clock[0] += 2.0
        return result

    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0])
    monkeypatch.setattr(endpoint, "_frontier_proofs", slow_prepare)
    with pytest.raises(RuntimeBudgetIncomplete) as paused:
        with use_search_runtime(**_runtime_kwargs(tmp_path / "prepare", rows)):
            _enumerate(rows, frontier)

    assert paused.value.reason == "local_enumeration_budget_exhausted"
    assert proof_calls == 1

    with use_search_runtime(**_runtime_kwargs(tmp_path / "prepare", rows)):
        resumed = _enumerate(rows, frontier)
    assert proof_calls == 1

    clock[0] = 0.0
    monkeypatch.setattr(endpoint, "_frontier_proofs", _fake_frontier_proofs)
    reference = _enumerate(rows, frontier)

    assert resumed["proposals"] == reference["proposals"]
    assert resumed["enumeration"]["node_count"] == reference["enumeration"]["node_count"]


def test_runtime_resumes_local_dfs_twice_without_changing_order(
    tmp_path, monkeypatch
):
    rows, frontier = _branching_case()
    clock = [0.0]
    slice_control = {"checks": 0, "pause_at": 4}
    original_check = endpoint.runtime_check

    def controlled_check(stage):
        original_check(stage)
        if stage == "endpoint_dfs":
            slice_control["checks"] += 1
            if slice_control["checks"] == slice_control["pause_at"]:
                clock[0] += 2.0

    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0])
    monkeypatch.setattr(endpoint, "runtime_check", controlled_check)
    monkeypatch.setattr(endpoint, "_frontier_proofs", _fake_frontier_proofs)
    root = tmp_path / "two-pauses"

    with pytest.raises(RuntimeBudgetIncomplete) as first:
        with use_search_runtime(**_runtime_kwargs(root, rows)):
            _enumerate(rows, frontier)
    first_cursor = first.value.resume_cursor

    slice_control.update(checks=0, pause_at=3)
    with pytest.raises(RuntimeBudgetIncomplete) as second:
        with use_search_runtime(**_runtime_kwargs(root, rows)):
            _enumerate(rows, frontier)
    assert second.value.resume_cursor != first_cursor

    slice_control.update(checks=0, pause_at=10_000)
    with use_search_runtime(**_runtime_kwargs(root, rows)):
        resumed = _enumerate(rows, frontier)

    clock[0] = 0.0
    slice_control.update(checks=0, pause_at=10_000)
    with use_search_runtime(**_runtime_kwargs(tmp_path / "uninterrupted", rows)):
        uninterrupted = _enumerate(rows, frontier)

    assert resumed["proposals"] == uninterrupted["proposals"]
    assert resumed["enumeration"]["node_count"] == uninterrupted["enumeration"]["node_count"]


def test_global_runtime_deadline_saves_dfs_cursor_and_resumes(tmp_path, monkeypatch):
    rows, frontier = _branching_case()
    original_check = endpoint.runtime_check
    control = {"dfs_checks": 0, "expire_at": 4}

    def expire_runtime(stage):
        if stage == "endpoint_dfs":
            control["dfs_checks"] += 1
            if control["dfs_checks"] == control["expire_at"]:
                runtime = current_search_runtime()
                assert runtime is not None
                runtime.deadline = runtime.started - 1.0
        original_check(stage)

    monkeypatch.setattr(endpoint, "runtime_check", expire_runtime)
    monkeypatch.setattr(endpoint, "_frontier_proofs", _fake_frontier_proofs)
    root = tmp_path / "global-deadline"
    with pytest.raises(RuntimeBudgetIncomplete) as interrupted:
        with use_search_runtime(**_runtime_kwargs(root, rows)):
            _enumerate(rows, frontier, timeout_seconds=30.0)
    assert interrupted.value.reason == "execution_budget_exhausted"
    assert interrupted.value.resume_cursor.rsplit(":", 1)[-1] != "0"

    control.update(dfs_checks=0, expire_at=10_000)
    with use_search_runtime(**_runtime_kwargs(root, rows)):
        resumed = _enumerate(rows, frontier, timeout_seconds=30.0)
    with use_search_runtime(**_runtime_kwargs(tmp_path / "global-reference", rows)):
        reference = _enumerate(rows, frontier, timeout_seconds=30.0)

    assert resumed["proposals"] == reference["proposals"]
    assert resumed["enumeration"]["node_count"] == reference["enumeration"]["node_count"]


def test_completed_local_result_replays_after_outer_budget_expiry(tmp_path, monkeypatch):
    rows, frontier = _branching_case()
    monkeypatch.setattr(endpoint, "_frontier_proofs", _fake_frontier_proofs)
    root = tmp_path / "completed-local"

    with pytest.raises(RuntimeBudgetIncomplete):
        with use_search_runtime(**_runtime_kwargs(root, rows)) as runtime:
            completed = _enumerate(rows, frontier, timeout_seconds=30.0)
            runtime.deadline = runtime.started - 1.0

    monkeypatch.setattr(
        endpoint,
        "_frontier_proofs",
        lambda *_args, **_kwargs: pytest.fail("completed local DFS was recomputed"),
    )
    with use_search_runtime(**_runtime_kwargs(root, rows)):
        replayed = _enumerate(rows, frontier, timeout_seconds=30.0)

    assert replayed == completed


def test_interrupted_and_uninterrupted_local_search_charge_same_logical_time(
    tmp_path, monkeypatch
):
    rows, frontier = _branching_case()
    clock = [0.0]
    control = {"checks": 0, "expire": True}
    original_check = endpoint.runtime_check

    def timed_proofs(*args, **kwargs):
        result = _fake_frontier_proofs(*args, **kwargs)
        clock[0] += 2.0
        return result

    def timed_check(stage):
        if stage == "endpoint_dfs":
            control["checks"] += 1
            if control["expire"] and control["checks"] == 3:
                runtime = current_search_runtime()
                assert runtime is not None
                runtime.deadline = clock[0]
                original_check(stage)
            original_check(stage)
            clock[0] += 1.0
            return
        original_check(stage)

    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0])
    monkeypatch.setattr(runtime_module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(endpoint, "_frontier_proofs", timed_proofs)
    monkeypatch.setattr(endpoint, "runtime_check", timed_check)
    interrupted_root = tmp_path / "logical-interrupted"

    with pytest.raises(RuntimeBudgetIncomplete):
        with use_search_runtime(
            **{
                **_runtime_kwargs(interrupted_root, rows),
                "budget_seconds": 100.0,
            }
        ):
            _enumerate(rows, frontier, timeout_seconds=100.0)

    control.update(checks=0, expire=False)
    with use_search_runtime(
        **{**_runtime_kwargs(interrupted_root, rows), "budget_seconds": 100.0}
    ):
        interrupted_result = _enumerate(rows, frontier, timeout_seconds=100.0)
    with use_search_runtime(
        **{**_runtime_kwargs(interrupted_root, rows), "budget_seconds": 100.0}
    ) as replay:
        before = replay.replayed_seconds
        assert _enumerate(rows, frontier, timeout_seconds=100.0) == interrupted_result
        interrupted_charge = replay.replayed_seconds - before

    clock[0] = 0.0
    control.update(checks=0, expire=False)
    uninterrupted_root = tmp_path / "logical-uninterrupted"
    with use_search_runtime(
        **{**_runtime_kwargs(uninterrupted_root, rows), "budget_seconds": 100.0}
    ):
        uninterrupted_result = _enumerate(rows, frontier, timeout_seconds=100.0)
    with use_search_runtime(
        **{**_runtime_kwargs(uninterrupted_root, rows), "budget_seconds": 100.0}
    ) as replay:
        before = replay.replayed_seconds
        assert _enumerate(rows, frontier, timeout_seconds=100.0) == uninterrupted_result
        uninterrupted_charge = replay.replayed_seconds - before

    assert interrupted_result["proposals"] == uninterrupted_result["proposals"]
    assert interrupted_charge == uninterrupted_charge


def test_slow_checkpoint_io_does_not_inflate_local_logical_charge(
    tmp_path, monkeypatch
):
    rows, frontier = _branching_case()
    clock = [0.0]
    io_delay = [0.0]
    original_check = endpoint.runtime_check
    original_atomic = runtime_module._atomic
    original_read = runtime_module.SearchRuntime._read

    def timed_proofs(*args, **kwargs):
        result = _fake_frontier_proofs(*args, **kwargs)
        clock[0] += 2.0
        return result

    def timed_check(stage):
        original_check(stage)
        if stage == "endpoint_dfs":
            clock[0] += 1.0

    def slow_atomic(*args, **kwargs):
        result = original_atomic(*args, **kwargs)
        clock[0] += io_delay[0]
        return result

    def slow_read(path):
        result = original_read(path)
        clock[0] += io_delay[0]
        return result

    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0])
    monkeypatch.setattr(runtime_module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(endpoint, "_frontier_proofs", timed_proofs)
    monkeypatch.setattr(endpoint, "runtime_check", timed_check)
    monkeypatch.setattr(runtime_module, "_atomic", slow_atomic)
    monkeypatch.setattr(
        runtime_module.SearchRuntime, "_read", staticmethod(slow_read)
    )

    def completed_charge(root, delay):
        clock[0] = 0.0
        io_delay[0] = delay
        options = {**_runtime_kwargs(root, rows), "budget_seconds": 10_000.0}
        with use_search_runtime(**options):
            result = _enumerate(rows, frontier, timeout_seconds=600.0)
        completion_wall = clock[0]
        with use_search_runtime(**options) as replay:
            before = replay.replayed_seconds
            assert _enumerate(rows, frontier, timeout_seconds=600.0) == result
            charge = replay.replayed_seconds - before
        return charge, completion_wall

    fast_charge, fast_wall = completed_charge(tmp_path / "io-fast", 0.0)
    slow_charge, slow_wall = completed_charge(tmp_path / "io-slow", 7.0)

    assert slow_wall > fast_wall
    assert slow_charge == fast_charge


def test_resume_checkpoint_io_does_not_consume_local_compute_slice(
    tmp_path, monkeypatch
):
    rows, frontier = _branching_case()
    clock = [0.0]
    io_delay = [0.0]
    control = {"checks": 0, "pause": True}
    original_check = endpoint.runtime_check
    original_read = runtime_module.SearchRuntime._read

    def controlled_check(stage):
        original_check(stage)
        if stage == "endpoint_dfs":
            control["checks"] += 1
            if control["pause"] and control["checks"] == 3:
                clock[0] += 2.0

    def slow_read(path):
        result = original_read(path)
        clock[0] += io_delay[0]
        return result

    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0])
    monkeypatch.setattr(runtime_module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(endpoint, "runtime_check", controlled_check)
    monkeypatch.setattr(endpoint, "_frontier_proofs", _fake_frontier_proofs)
    monkeypatch.setattr(
        runtime_module.SearchRuntime, "_read", staticmethod(slow_read)
    )
    root = tmp_path / "resume-io-budget"
    options = {**_runtime_kwargs(root, rows), "budget_seconds": 100.0}

    with pytest.raises(RuntimeBudgetIncomplete) as first:
        with use_search_runtime(**options):
            _enumerate(rows, frontier, timeout_seconds=1.0)
    first_generation = int(first.value.resume_cursor.rsplit(":", 1)[-1])
    assert first_generation > 0

    clock[0] = 0.0
    io_delay[0] = 2.0
    control.update(checks=0, pause=False)
    with use_search_runtime(**options) as resumed_runtime:
        resumed = _enumerate(rows, frontier, timeout_seconds=1.0)

    assert resumed["status"] == "ok"
    assert resumed["enumeration"]["node_count"] > 0
    assert resumed_runtime.cursor_generation > first_generation


def test_without_runtime_retains_original_path_and_node_caps(monkeypatch):
    rows, frontier = _branching_case()
    monkeypatch.setattr(endpoint, "_frontier_proofs", _fake_frontier_proofs)

    path_limited = _enumerate(rows, frontier, max_paths=2)
    node_limited = _enumerate(rows, frontier, node_cap=2)

    assert path_limited["enumeration"]["truncated"] is True
    assert path_limited["proposal_count"] == 2
    assert path_limited["enumeration"]["node_count"] <= 100
    assert node_limited["enumeration"]["truncated"] is True
    assert node_limited["enumeration"]["node_count"] == 2
    assert node_limited["proposal_count"] <= 32
