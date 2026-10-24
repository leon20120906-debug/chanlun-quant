from __future__ import annotations

from typing import Any, Mapping, Sequence

import pytest

from scripts.audit import analyze_l0_adjacent_boundary_gates as gates


def _segments(count: int = 16) -> list[dict[str, Any]]:
    return [
        {
            "idx": index,
            "global_idx": index,
            "dir": "UP" if index % 2 else "DOWN",
            "p1": float(index),
            "p2": float(index + (1 if index % 2 else -1)),
            "high": float(index + 2),
            "low": float(index - 2),
        }
        for index in range(1, count + 1)
    ]


def _unit(start: int, end: int, direction: str, **extra: Any) -> dict[str, Any]:
    return {
        "unit_type": "walk",
        "start_seg_idx": start,
        "end_seg_idx": end,
        "segment_indices": list(range(start, end + 1)),
        "segment_count": end - start + 1,
        "direction": direction,
        "is_sure": True,
        **extra,
    }


def _units(**middle_extra: Any) -> list[dict[str, Any]]:
    return [
        _unit(1, 3, "down"),
        _unit(4, 8, "up", **middle_extra),
        _unit(9, 13, "down"),
        _unit(14, 16, "up"),
    ]


def _install_common_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    candidate_confirmation: bool = True,
    new_move: float = 3.0,
    violations: Sequence[str] = (),
) -> None:
    monkeypatch.setattr(gates, "_confirmed_walk", lambda unit, segment_by_idx: (True, "confirmed"))

    def candidate(
        domain: Sequence[int],
        *,
        segment_by_idx: Mapping[int, Mapping[str, Any]],
        start_offset: int,
        length: int,
    ) -> dict[str, Any]:
        indices = list(domain[start_offset : start_offset + length])
        return {
            "unit_type": "walk",
            "start_seg_idx": indices[0],
            "end_seg_idx": indices[-1],
            "segment_indices": indices,
            "segment_count": len(indices),
            "direction": "up" if start_offset == 0 else "down",
            "trace_new": True,
        }

    monkeypatch.setattr(gates, "_candidate", candidate)
    monkeypatch.setattr(
        gates,
        "_candidate_confirmation",
        lambda candidate, segment_by_idx: (candidate_confirmation, "test"),
    )
    monkeypatch.setattr(
        gates,
        "_move",
        lambda unit, segment_by_idx: new_move if unit.get("trace_new") else 1.0,
    )
    import chan_recursive_engine.pipeline.l0_movement_classifier as classifier

    monkeypatch.setattr(classifier, "_walk_structure_violations", lambda indices, segment_by_idx: list(violations))


def _minus_two_trace(rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
    return next(row for row in rows if row["pair_position"] == 1 and row["delta"] == -2)


def test_gate_trace_accepts_fully_legal_internal_shift(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_common_stubs(monkeypatch)
    trace = _minus_two_trace(gates.enumerate_boundary_gate_traces(_units(), _segments()))
    assert trace["first_rejection_gate"] is None
    assert trace["accepted"] is True
    assert trace["boundary_after"] == 6


def test_gate_trace_reports_explicit_pair_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_common_stubs(monkeypatch)
    trace = _minus_two_trace(
        gates.enumerate_boundary_gate_traces(
            _units(connector_global_indices=[7]),
            _segments(),
        )
    )
    assert trace["first_rejection_gate"] == "pair_protection"
    assert "connector_global_indices" in trace["protection_reasons"]["left"]


def test_gate_trace_reports_structure_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_common_stubs(monkeypatch, violations=("center_dd_gg_overlap",))
    trace = _minus_two_trace(gates.enumerate_boundary_gate_traces(_units(), _segments()))
    assert trace["first_rejection_gate"] == "left_structure"
    assert trace["left_structure_violations"] == ["center_dd_gg_overlap"]


def test_gate_trace_reports_confirmation_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_common_stubs(monkeypatch, candidate_confirmation=False)
    trace = _minus_two_trace(gates.enumerate_boundary_gate_traces(_units(), _segments()))
    assert trace["first_rejection_gate"] == "left_confirmation"


def test_gate_trace_reports_nonpositive_gain(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_common_stubs(monkeypatch, new_move=0.5)
    trace = _minus_two_trace(gates.enumerate_boundary_gate_traces(_units(), _segments()))
    assert trace["first_rejection_gate"] == "favorable_gain_positive"
    assert trace["favorable_gain"] < 0


def test_candidate_adapter_supplies_walk_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    import chan_recursive_engine.pipeline.l0_movement_classifier as classifier

    monkeypatch.setattr(
        classifier,
        "_legal_simple_walk_candidate",
        lambda *args, **kwargs: {
            "start_seg_idx": 4,
            "end_seg_idx": 6,
            "segment_indices": [4, 5, 6],
            "direction": "up",
        },
    )
    candidate = gates._candidate(
        [4, 5, 6],
        segment_by_idx={row["idx"]: row for row in _segments(6)},
        start_offset=0,
        length=3,
    )
    assert candidate is not None
    assert candidate["unit_type"] == "walk"
    assert candidate["segment_count"] == 3


def test_early_outer_rejection_keeps_boundary_and_pair_protection_facts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _units(connector_count=1)
    rows[-1]["frozen"] = True
    monkeypatch.setattr(
        gates,
        "_confirmed_walk",
        lambda unit, segment_by_idx: (
            (False, "protected:frozen") if unit.get("frozen") else (True, "confirmed")
        ),
    )
    trace = _minus_two_trace(gates.enumerate_boundary_gate_traces(rows, _segments()))
    assert trace["first_rejection_gate"] == "outer_confirmed"
    assert trace["boundary_after"] == 6
    assert "connector_count" in trace["protection_reasons"]["left"]
