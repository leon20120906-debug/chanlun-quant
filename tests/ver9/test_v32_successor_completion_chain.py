from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import (
    _new_v28_endpoint_proof_cache,
    _v27_completed_candidate_graph,
    _v27_extreme_reverse_filtered_graph,
    _v30_q0_survivor_graph,
    _v30_three_seg_strict_successor_qualified_graph,
    build_candidates,
)


ROOT = Path(__file__).resolve().parents[2]
FAILED_RESULTS = (
    ROOT / "review" / "v31_rule_change_rebaseline_20261004" / "final" / "results"
)


def _load_rows(stub: str) -> list[dict[str, Any]]:
    path = FAILED_RESULTS / stub / "failed_bundle.json.gz"
    bundle = json.loads(gzip.decompress(path.read_bytes()))
    return [dict(row) for row in bundle["watch_segments_by_level"]["L0"]]


def _exact_candidate_graph(
    rows: Sequence[Mapping[str, Any]],
    ranges: Sequence[tuple[int, int]],
) -> tuple[
    dict[int, list[dict[str, Any]]],
    L0ThirdBspContext,
    dict[int, Mapping[str, Any]],
    Any,
]:
    positions = {int(row["idx"]): offset for offset, row in enumerate(rows)}
    by_idx = {int(row["idx"]): row for row in rows}
    context = L0ThirdBspContext(rows)
    starts = sorted({positions[start] for start, _end in ranges})
    end_limits = {
        positions[start]: max(
            positions[end] for range_start, end in ranges if range_start == start
        )
        for start in {start for start, _end in ranges}
    }
    proof_cache = _new_v28_endpoint_proof_cache(
        rows,
        third_bsp_context=context,
        segment_by_idx=by_idx,
    )
    raw, _diagnostics = build_candidates(
        rows,
        endpoint_policy="legacy_compatible",
        third_bsp_context=context,
        apply_third_bsp_gate=True,
        _start_offsets=starts,
        _end_limits=end_limits,
        _apply_reverse_origin_gate=False,
        _segment_by_idx=by_idx,
        _v28_proof_cache=proof_cache,
    )
    expected = set(ranges)
    exact = {
        start: [
            dict(candidate)
            for candidate in options
            if (
                int(candidate["start_seg_idx"]),
                int(candidate["end_seg_idx"]),
            )
            in expected
        ]
        for start, options in raw.items()
    }
    assert {
        (int(candidate["start_seg_idx"]), int(candidate["end_seg_idx"]))
        for options in exact.values()
        for candidate in options
    } == expected
    return exact, context, by_idx, proof_cache


def _edge(
    graph: Mapping[int, Sequence[Mapping[str, Any]]],
    rows: Sequence[Mapping[str, Any]],
    start_idx: int,
    end_idx: int,
) -> tuple[int, int]:
    positions = {int(row["idx"]): offset for offset, row in enumerate(rows)}
    start = positions[start_idx]
    end = positions[end_idx] + 1
    assert any(
        int(candidate["end_offset"]) + 1 == end
        for candidate in graph.get(start, ())
    )
    return start, end


def _solve(
    rows: Sequence[Mapping[str, Any]],
    raw: Mapping[int, Sequence[Mapping[str, Any]]],
    context: L0ThirdBspContext,
    by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any,
    *,
    supplied_qualification_witnesses: Mapping[
        tuple[int, int], Mapping[str, Any]
    ]
    | None = None,
) -> tuple[
    dict[int, list[dict[str, Any]]],
    dict[int, list[dict[str, Any]]],
    dict[tuple[int, int], dict[str, Any]],
    dict[tuple[int, int], dict[str, Any]],
]:
    q0, _q0_rejections = _v27_extreme_reverse_filtered_graph(
        rows,
        raw,
        third_bsp_context=context,
        segment_by_idx=by_idx,
        proof_cache=proof_cache,
    )
    qualified, _reverse_rejections, qualification_witnesses = (
        _v30_three_seg_strict_successor_qualified_graph(
            rows,
            raw,
            q0,
            third_bsp_context=context,
            segment_by_idx=by_idx,
            proof_cache=proof_cache,
        )
    )
    strict_roots = _v30_q0_survivor_graph(q0, qualified)
    completed, confirmations = _v27_completed_candidate_graph(
        rows,
        qualified,
        allow_strict_successor_confirmation=True,
        strict_confirmation_graph=strict_roots,
        strict_successor_qualification_witnesses=(
            supplied_qualification_witnesses
            if supplied_qualification_witnesses is not None
            else qualification_witnesses
        ),
    )
    return qualified, completed, qualification_witnesses, confirmations


@pytest.mark.parametrize(
    ("stub", "ranges", "a", "b", "c", "root", "invalid_long_root"),
    [
        (
            "USDJPY_KL_TYPE_K_1M",
            ((62, 66), (67, 69), (70, 72), (70, 78), (73, 75)),
            (62, 66),
            (67, 69),
            (70, 72),
            (73, 75),
            (70, 78),
        ),
        (
            "德国40指数_KL_TYPE_K_1M",
            ((1900, 1904), (1900, 1906), (1905, 1907), (1908, 1910), (1911, 1913)),
            (1900, 1904),
            (1905, 1907),
            (1908, 1910),
            (1911, 1913),
            None,
        ),
    ],
)
def test_real_dead_frontiers_complete_through_acyclic_successor_chain(
    stub: str,
    ranges: Sequence[tuple[int, int]],
    a: tuple[int, int],
    b: tuple[int, int],
    c: tuple[int, int],
    root: tuple[int, int],
    invalid_long_root: tuple[int, int] | None,
) -> None:
    rows = _load_rows(stub)
    raw, context, by_idx, proof_cache = _exact_candidate_graph(rows, ranges)
    qualified, completed, qualification_witnesses, confirmations = _solve(
        rows, raw, context, by_idx, proof_cache
    )

    a_edge = _edge(qualified, rows, *a)
    b_edge = _edge(qualified, rows, *b)
    c_edge = _edge(qualified, rows, *c)
    root_edge = _edge(qualified, rows, *root)
    assert invalid_long_root is None or all(
        not (
            int(candidate["start_seg_idx"]) == invalid_long_root[0]
            and int(candidate["end_seg_idx"]) == invalid_long_root[1]
        )
        for options in qualified.values()
        for candidate in options
    )
    assert _edge(completed, rows, *a) == a_edge
    assert _edge(completed, rows, *b) == b_edge
    assert _edge(completed, rows, *c) == c_edge
    assert root_edge not in confirmations

    root_end_idx = root[1]
    for edge in (a_edge, b_edge, c_edge):
        witness = confirmations[edge]
        assert witness["confirmation_effective_seg_idx"] == root_end_idx
        assert witness["evidence_confirmation_asof_seg_idx"] == root_end_idx
        assert witness["confirmation_root_range"] == list(root)
        assert witness["confirmation_root_natural_q0"] is True
        assert witness["confirmation_root_terminal_is_directional_extreme"] is True
    assert qualification_witnesses[b_edge]["qualified_by_strict_successor"] is True
    assert qualification_witnesses[c_edge]["qualified_by_strict_successor"] is True
    assert confirmations[a_edge]["confirmation_channel"] == "completed_successor_chain"


def test_chain_requires_a_live_confirmed_root_and_ignores_supplied_timing() -> None:
    rows = _load_rows("USDJPY_KL_TYPE_K_1M")
    ranges = ((62, 66), (67, 69), (70, 72), (70, 78), (73, 75))
    raw, context, by_idx, proof_cache = _exact_candidate_graph(rows, ranges)
    valid = _solve(rows, raw, context, by_idx, proof_cache)
    qualified, _completed, qualification_witnesses, _confirmations = valid
    positions = {int(row["idx"]): offset for offset, row in enumerate(rows)}

    forged = {
        edge: {**dict(witness), "confirmation_effective_seg_idx": 999_999}
        for edge, witness in qualification_witnesses.items()
    }
    strict_roots_source, _ = _v27_extreme_reverse_filtered_graph(
        rows,
        raw,
        third_bsp_context=context,
        segment_by_idx=by_idx,
        proof_cache=proof_cache,
    )
    strict_roots = _v30_q0_survivor_graph(strict_roots_source, qualified)
    _completed, rebuilt = _v27_completed_candidate_graph(
        rows,
        qualified,
        allow_strict_successor_confirmation=True,
        strict_confirmation_graph=strict_roots,
        strict_successor_qualification_witnesses=forged,
    )
    assert rebuilt[(positions[62], positions[66] + 1)][
        "confirmation_effective_seg_idx"
    ] == 75

    root_start = positions[73]
    no_root_raw = {
        start: [
            candidate
            for candidate in options
            if not (
                int(candidate["start_seg_idx"]) == 70
                and int(candidate["end_seg_idx"]) == 78
            )
        ]
        for start, options in raw.items()
        if start != root_start
    }
    no_root_qualified, no_root_completed, _q, _c = _solve(
        rows, no_root_raw, context, by_idx, proof_cache
    )
    assert all(
        int(candidate["end_seg_idx"]) != 72
        for candidate in no_root_qualified.get(positions[70], ())
    )
    assert not no_root_completed.get(positions[62])

    unconfirmed_rows = [dict(row) for row in rows]
    unconfirmed_rows[positions[73]]["is_sure"] = False
    unconfirmed_raw, unconfirmed_context, unconfirmed_by_idx, unconfirmed_cache = (
        _exact_candidate_graph(unconfirmed_rows, ranges)
    )
    unconfirmed_qualified, unconfirmed_completed, _q, _c = _solve(
        unconfirmed_rows,
        unconfirmed_raw,
        unconfirmed_context,
        unconfirmed_by_idx,
        unconfirmed_cache,
    )
    assert all(
        int(candidate["end_seg_idx"]) != 72
        for candidate in unconfirmed_qualified.get(positions[70], ())
    )
    assert not unconfirmed_completed.get(positions[62])
