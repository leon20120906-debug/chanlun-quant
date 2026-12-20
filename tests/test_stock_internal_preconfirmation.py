from __future__ import annotations

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()

from a_share_scanner import internal_trend_proof as proof_module


def _stamp(index: int) -> str:
    start = datetime(2026, 11, 17, 9, 35)
    return (start + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M:%S")


class _RoleContext:
    def __init__(self, _rows: object) -> None:
        pass

    def select_role_interpretation(self, *_args: object, **_kwargs: object) -> dict:
        return {
            "valid": True,
            "walk_direction": "down",
            "segment_count": 5,
            "segment_roles": [],
            "protected_structure_violations": [],
            "hard_structure_violations": [],
            "candidate_selection": {"selected_interpretation_hard_clean": True},
        }


def _fixture(monkeypatch: pytest.MonkeyPatch, *, centers: bool = True,
             divergent: bool = True) -> tuple[dict, dict, list[dict]]:
    prices = [12.0, 10.0, 11.0, 9.0, 10.0, 8.0, 8.25]
    rows = [
        {
            "time": _stamp(index), "closed_at": _stamp(index),
            "open": price, "high": price, "low": price, "close": price,
            "volume": 100,
        }
        for index, price in enumerate(prices)
    ]
    strokes = []
    for index in range(1, 6):
        direction = "down" if index % 2 else "up"
        strokes.append({
            "idx": index,
            "direction": direction,
            "t1": _stamp(index - 1),
            "t2": _stamp(index),
            "p1": prices[index - 1],
            "p2": prices[index],
            "begin_bar_idx": index - 1,
            "end_bar_idx": index,
            "end_klc_idx": index,
            "is_sure": index < 5,
            "is_virtual": False,
        })
    raw = {
        "idx": 0, "direction": "down", "t1": _stamp(0), "t2": _stamp(5),
        "p1": 12.0, "p2": 8.0, "begin_idx": 0, "end_idx": 5,
        "is_sure": False,
    }
    native = {
        "idx": 10, "direction": "down", "t1": _stamp(0), "t2": _stamp(5),
        "p1": 12.0, "p2": 8.0, "begin_bar_idx": 0, "end_bar_idx": 5,
        "constituent_stroke_indices": [1, 2, 3, 4, 5], "is_sure": False,
    }
    atom = {
        **raw, "idx": 1, "low": 8.0, "high": 12.0,
        "source_root_l0_segment_indices": [1],
    }
    rust = {
        "segments": [raw],
        "terminal_source": {
            "as_of_bar_time": rows[-1]["time"],
            "segments": [native],
            "strokes": strokes,
            "fractals": [],
        },
    }

    center_rows = (
        [
            {"center_id": 1, "start_seg_idx": 2, "end_seg_idx": 2,
             "segment_indices": [2], "zd": 10.0, "zg": 11.0},
            {"center_id": 2, "start_seg_idx": 4, "end_seg_idx": 4,
             "segment_indices": [4], "zd": 8.5, "zg": 9.5},
        ]
        if centers else []
    )
    candidate = {
        "segment_indices": [1, 2, 3, 4, 5],
        "hard_structure_violations": [],
        "protected_structure_violations": [],
        "third_bsp_boundary_violations": [],
        "third_bsp_return_violations": [],
        "third_bsp_return_events": [],
    }
    monkeypatch.setattr(proof_module, "normalize_source", lambda value: value)
    monkeypatch.setattr(proof_module, "L0ThirdBspContext", _RoleContext)
    monkeypatch.setattr(
        proof_module, "build_candidates",
        lambda *_args, **_kwargs: ({0: [candidate]}, {"bounded": True}),
    )
    monkeypatch.setattr(proof_module, "role_centers", lambda _unit: center_rows)
    monkeypatch.setattr(proof_module, "center_range_violations", lambda *_args: [])
    monkeypatch.setattr(
        proof_module, "complete_outer_intervals",
        lambda *_args, **_kwargs: ([strokes[0]], [strokes[-1]]),
    )

    def span(items: list[dict], *, direction: str) -> dict:
        first, last = items[0], items[-1]
        return {
            "direction": direction,
            "t1": first["t1"], "t2": last["t2"],
            "p1": first["p1"], "p2": last["p2"],
            "low": min(min(row["p1"], row["p2"]) for row in items),
            "high": max(max(row["p1"], row["p2"]) for row in items),
            "source_atomic_segment_indices": [int(row["idx"]) for row in items],
        }

    monkeypatch.setattr(proof_module, "interval_span", span)
    monkeypatch.setattr(
        proof_module, "build_segment_macd_metrics_by_idx",
        lambda **_kwargs: {index: {"macd_revision": "macd-v1"} for index in range(1, 6)},
    )
    monkeypatch.setattr(
        proof_module, "interval_macd_metrics",
        lambda *_args, **_kwargs: {"available": True},
    )
    monkeypatch.setattr(
        proof_module, "strict_segment_macd_divergence",
        lambda *_args, **_kwargs: {
            "available": True,
            "strict_macd_divergence": divergent,
        },
    )
    return atom, rust, rows


def _prove(monkeypatch: pytest.MonkeyPatch, **fixture_options: bool) -> dict:
    atom, rust, rows = _fixture(monkeypatch, **fixture_options)
    return proof_module.verify_parent_bound_internal_front(
        direction="down",
        root_l0_segment_index=1,
        source_atom=atom,
        rust_payload=rust,
        klines=rows,
        allow_pending_fractal=True,
    )


def test_pending_fractal_requires_explicit_observation_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    atom, rust, rows = _fixture(monkeypatch)
    strict = proof_module.verify_parent_bound_internal_front(
        direction="down", root_l0_segment_index=1, source_atom=atom,
        rust_payload=rust, klines=rows,
    )
    assert strict["reasons"] == ["internal_front_terminal_fractal_missing"]
    assert strict.get("preconfirmation_verified") is not True

    pending = proof_module.verify_parent_bound_internal_front(
        direction="down", root_l0_segment_index=1, source_atom=atom,
        rust_payload=rust, klines=rows, allow_pending_fractal=True,
    )
    assert pending["verified"] is False and pending["qualified"] is False
    assert pending["status"] == "PENDING_ENDPOINT_FRACTAL"
    assert pending["reasons"] == ["internal_front_terminal_fractal_missing"]
    assert pending["endpoint_fractal"] == {
        "type": "bottom", "confirmed": False, "fractal_idx": None,
        "middle_raw_end_bar_idx": 5, "formed_at_bar_idx": None,
        "right_raw_end_bar_idx": None, "formed_at_time": None,
        "evidence_time": None,
    }
    assert proof_module.internal_front_preconfirmation_verified(
        pending, expected_direction="down",
    ) is True
    assert proof_module.internal_front_proof_verified(pending) is False


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"centers": False}, "internal_front_two_separated_centers_missing"),
        ({"divergent": False}, "internal_front_complete_A_C_not_divergent"),
    ],
)
def test_pending_fractal_does_not_bypass_later_structure_gates(
    monkeypatch: pytest.MonkeyPatch, options: dict[str, bool], reason: str,
) -> None:
    proof = _prove(monkeypatch, **options)
    assert proof["verified"] is False and proof["qualified"] is False
    assert proof["reasons"] == [reason]
    assert proof.get("preconfirmation_verified") is not True
    assert proof_module.internal_front_preconfirmation_verified(proof) is False


def test_pending_fractal_proof_rejects_semantic_tampering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proof = _prove(monkeypatch)
    assert proof_module.internal_front_preconfirmation_verified(proof) is True

    tampered = deepcopy(proof)
    tampered["endpoint_fractal"]["middle_raw_end_bar_idx"] = 4
    tampered["proof_revision"] = proof_module.internal_front_proof_revision(tampered)
    assert proof_module.internal_front_preconfirmation_verified(tampered) is False

    forged = deepcopy(proof)
    forged["endpoint_fractal"]["confirmed"] = True
    forged["proof_revision"] = proof_module.internal_front_proof_revision(forged)
    assert proof_module.internal_front_preconfirmation_verified(forged) is False
    assert proof_module.internal_front_proof_verified(forged) is False
