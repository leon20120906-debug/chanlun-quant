from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "rust_core/src"), str(ROOT / "delivery/src")]

from chan_bsp.online import predictive_window_evidence as evidence


def _stamp(index: int) -> str:
    return (
        datetime(2026, 11, 29, 9, 0) + timedelta(minutes=index)
    ).strftime("%Y-%m-%d %H:%M:%S")


class _MacdPrefix:
    periods = {"fast": 24, "slow": 52, "signal": 18}
    revision = "prefix-revision"
    area_unit = "sum_abs_directional_histogram_per_closed_bar"

    def __init__(self) -> None:
        self.rows = [
            {"time_key": _stamp(index), "macd": value}
            for index, value in enumerate([-3.0, -2.0, -1.5, -1.0, -0.5])
        ]

    def position(self, time: str) -> int:
        return next(
            index
            for index, row in enumerate(self.rows)
            if row["time_key"] == time
        )

    def directional_area(self, start: str, end: str, direction: str) -> float:
        values = [
            float(row["macd"])
            for row in self.rows
            if start < row["time_key"] <= end
        ]
        if direction == "down":
            return sum(max(-value, 0.0) for value in values)
        return sum(max(value, 0.0) for value in values)


def _bars() -> list[dict]:
    bars = [
        {
            "time": _stamp(index),
            "open": 10.0 - index,
            "high": 10.5 - index,
            "low": 9.5 - index,
            "close": 10.0 - index,
        }
        for index in range(5)
    ]
    bars[3]["low"] = 7.0
    bars[4].update(open=7.5, high=8.0, low=7.25, close=7.4)
    return bars


def _terminal(p2: float = 7.0, t2: str | None = None) -> dict:
    return {
        "schema_version": 1,
        "as_of_bar_time": _stamp(4),
        "as_of_close_time": _stamp(5),
        "segments": [
            {
                "idx": 20,
                "direction": "down",
                "t1": _stamp(2),
                "t2": t2 or _stamp(3),
                "p1": 8.0,
                "p2": p2,
                "begin_bar_idx": 2,
                "end_bar_idx": 3,
                "is_sure": False,
            }
        ],
        "fractals": [
            {
                "idx": 4,
                "type": "bottom",
                "confirmed": True,
                "formed_at_bar_idx": 4,
                "formed_at_time": _stamp(5),
                "middle": {
                    "raw_begin_bar_idx": 3,
                    "raw_end_bar_idx": 3,
                    "low": p2,
                },
                "right": {"raw_end_bar_idx": 4, "time_end": _stamp(4)},
            }
        ],
    }


def _install_authority(monkeypatch, *, price_reason: bool = False, rebase: int = 0) -> None:
    atoms = {
        1: {"idx": 1, "direction": "down", "t1": _stamp(0), "t2": _stamp(1),
            "p1": 10.0, "p2": 8.0, "source_root_l0_segment_indices": [1 + rebase]},
        2: {"idx": 2, "direction": "up", "t1": _stamp(1), "t2": _stamp(2),
            "p1": 8.0, "p2": 9.0, "source_root_l0_segment_indices": [2 + rebase]},
        3: {"idx": 3, "direction": "down", "t1": _stamp(2), "t2": _stamp(3),
            "p1": 9.0, "p2": 8.0, "source_root_l0_segment_indices": [3 + rebase]},
        9: {
            "idx": 9,
            "direction": "down",
            "t1": _stamp(2),
            "t2": _stamp(3),
            "p1": 8.0,
            "p2": 7.0,
            "source_root_l0_segment_indices": [9],
        },
    }
    owner = {
        "segment_indices": [1, 2, 3, 9],
        "forming_complete_role_diagnostic": {"valid": True},
        "_internal_owner_health_reasons": [],
    }
    centers = [
        {"core_segment_indices": [1], "segment_indices": [1]},
        {"core_segment_indices": [2, 3], "segment_indices": [2, 3]},
    ]
    monkeypatch.setattr(evidence, "_l0_report", lambda _bundle: {})
    monkeypatch.setattr(evidence, "_healthy_owner", lambda _report: (owner, atoms))
    monkeypatch.setattr(evidence, "role_centers", lambda _owner: centers)
    monkeypatch.setattr(evidence, "_bind_watch_atom", lambda _native, _atoms: atoms[9])

    def outer(**_kwargs):
        reasons = ["outer_complete_A_C_area_not_divergent"]
        if price_reason:
            reasons.append("outer_C_price_not_beyond_A_and_center_envelope")
        return {
            "qualified": False,
            "reasons": reasons,
            "entry_interval": {
                "t1": _stamp(0),
                "t2": _stamp(1),
                "p1": 10.0,
                "source_root_l0_segment_indices": [1 + rebase],
                "source_atomic_segment_indices": [1],
            },
            "exit_interval": {
                "t1": _stamp(2),
                "t2": _stamp(3),
                "p1": 8.0,
                "source_root_l0_segment_indices": [9],
            },
            "current_extreme": not price_reason,
        }

    monkeypatch.setattr(evidence, "_outer_evidence", outer)
    monkeypatch.setattr(evidence, "_local_structure_blockers", lambda *_args: [])
    monkeypatch.setattr(evidence, "_extreme_path_blockers", lambda **_kwargs: [])


def _build(monkeypatch, *, terminal: dict | None = None, price_reason: bool = False, rebase: int = 0):
    _install_authority(monkeypatch, price_reason=price_reason, rebase=rebase)
    return evidence.build_predictive_window_evidence(
        bundle={"symbol": "XAUUSD", "base_level": "1M"},
        terminal_source=terminal or _terminal(),
        closed_klines=_bars(),
        macd_prefix=_MacdPrefix(),
        market_cutoff=_stamp(5),
        closed_bar_seq=5,
        source_revision="prefix-revision",
        symbol="XAUUSD",
        base_level="1M",
        legacy_observation={"quality_blocked": True, "hypotheses": [], "source_revision": "prefix-revision"},
        contract={"passed": True},
    )


def test_adapter_keeps_momentum_and_full_context_out_of_structure_gate(
    monkeypatch,
) -> None:
    result = _build(monkeypatch)
    assert result["status"] == "ok"
    row = result["observations"][0]
    assert row["schema_version"] == "chan_bsp_predictive_window_observation_v1"
    assert row["structure_ok"] is True
    assert row["price_position_ok"] is True
    assert row["a_directional_area"] == 2.0
    assert row["c_struct_directional_area"] == 1.0
    assert row["c_visible_directional_area"] == 1.5
    assert row["current_bar_directional_area"] == 0.5
    assert row["fractal_valid"] is True
    assert row["full_context_ok"] is False
    assert row["cost_gate_ok"] is None
    assert row["execution_allowed"] is False
    assert "legacy_quality_gate_blocked" in row["context_blockers"]


def test_opportunity_identity_excludes_extreme_and_revision(monkeypatch) -> None:
    first = _build(monkeypatch)["observations"][0]
    changed = _terminal(p2=6.8)
    changed["fractals"][0]["middle"]["low"] = 6.8
    second = _build(monkeypatch, terminal=changed, rebase=1000)["observations"][0]
    assert first["opportunity_id"] == second["opportunity_id"]
    assert first["current_extreme_price"] != second["current_extreme_price"]


def test_price_failure_is_separate_from_structure(monkeypatch) -> None:
    row = _build(monkeypatch, price_reason=True)["observations"][0]
    assert row["structure_ok"] is True
    assert row["price_position_ok"] is False
    assert row["price_position_blockers"] == [
        "outer_C_not_current_directional_extreme",
        "outer_C_price_not_beyond_A_and_center_envelope",
    ]


def test_single_center_uses_formal_pzbc_intervals() -> None:
    atoms = {
        1: {
            "idx": 1, "direction": "up", "t1": _stamp(0), "t2": _stamp(1),
            "p1": 8.0, "p2": 10.0, "low": 8.0, "high": 10.0,
            "is_sure": True, "source_root_l0_segment_indices": [1],
        },
        2: {
            "idx": 2, "direction": "down", "t1": _stamp(1), "t2": _stamp(2),
            "p1": 10.0, "p2": 9.0, "is_sure": True,
            "source_root_l0_segment_indices": [2],
        },
        3: {
            "idx": 3, "direction": "up", "t1": _stamp(2), "t2": _stamp(3),
            "p1": 9.0, "p2": 10.0, "is_sure": True,
            "source_root_l0_segment_indices": [3],
        },
        4: {
            "idx": 4, "direction": "down", "t1": _stamp(3), "t2": _stamp(4),
            "p1": 10.0, "p2": 9.0, "is_sure": True,
            "source_root_l0_segment_indices": [4],
        },
        5: {
            "idx": 5, "direction": "up", "t1": _stamp(4), "t2": _stamp(5),
            "p1": 9.0, "p2": 12.0, "low": 9.0, "high": 12.0,
            "is_sure": False, "source_root_l0_segment_indices": [5],
        },
    }
    center = {
        "core_start_seg_idx": 2,
        "end_seg_idx": 4,
        "segment_indices": [2, 3, 4],
        "connector_global_indices": [1],
        "leave_global_indices": [5],
    }
    result = evidence._single_center_evidence(
        owner={"direction": "up", "_internal_owner_health_reasons": []},
        atoms=atoms,
        center=center,
        atom=atoms[5],
        native=atoms[5],
    )
    assert result["structure_type"] == "single_center_consolidation_divergence"
    assert result["current_extreme"] is True
    assert result["reasons"] == []
    assert result["entry_interval"]["source_root_l0_segment_indices"] == [1]
    assert result["exit_interval"]["source_root_l0_segment_indices"] == [5]


def test_real_adapter_candidate_is_accepted_by_real_window_core(monkeypatch) -> None:
    from chan_bsp.online.predictive_window_observer import PredictiveWindowObserver

    row = _build(monkeypatch)["observations"][0]
    output = PredictiveWindowObserver(
        symbol="XAUUSD", base_level="1M", mode="shadow"
    ).observe_frame(
        observations=[row],
        clock={
            "as_of_bar_seq": 5,
            "as_of_bar_close_time": _stamp(5),
            "generation_seq": 1,
            "snapshot_revision": "prefix-revision",
            "rules_revision": "predictive-window-test",
        },
    )
    assert output["execution_allowed"] is False
    assert len(output["results"]) == 1


def test_extreme_path_rejects_intrabar_break_even_after_close_recovers() -> None:
    bars = _bars()
    bars[3].update(low=6.5, close=7.5, high=8.0)
    native = {"direction": "down", "t2": _stamp(2), "p2": 7.0}
    assert evidence._extreme_path_blockers(
        native=native,
        closed_klines=bars,
        macd_prefix=_MacdPrefix(),
    ) == ["current_extreme_broken_after_endpoint"]


def test_future_raw_fractal_index_cannot_borrow_a_past_timestamp(monkeypatch):
    terminal = _terminal()
    fx = terminal["fractals"][0]
    fx["formed_at_bar_idx"] = fx["right"]["raw_end_bar_idx"] = 100
    row = _build(monkeypatch, terminal=terminal)["observations"][0]
    assert row["fractal_valid"] is False
    assert row["fractal_confirmed_at"] is None


def test_positive_flags_do_not_override_quality_errors_or_imply_costs():
    hypothesis = {"side": "sell", "kind": "S1", "temporal_scope": "current",
                  "journal_lifecycle": "active", "operation_eligible": True, "policy_passed": True,
                  "anchor": {"stable_identity": {"time": _stamp(0), "price": 8.0}},
                  "cost_gate": {"source_revision": "r", "passed": True}}
    eligible, reasons, costs = evidence._full_context(
        legacy_observation={"quality_blocked": False, "source_revision": "r", "hypotheses": [hypothesis]},
        side="sell", bsp_code="1S", c_span={"t1": _stamp(0), "p1": 8.0}, source_revision="r",
        contract={"passed": True, "error_count": 1, "errors": ["hard_structure_failure"]})
    assert eligible is False and costs is None
    assert "hard_structure_failure" in reasons and "execution_cost_gate_unknown" in reasons
