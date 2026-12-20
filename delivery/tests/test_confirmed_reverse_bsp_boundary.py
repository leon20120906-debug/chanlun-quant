"""Self-contained V68 red/green regression for a confirmed reverse BSP cut.

The 19 rows are the real p1/p2/low/high values of XAUUSD seg180..198,
renumbered locally as 1..19.  Local 15/18/19 map to the observed 194/197/198
confirmation prefixes.  No acceptance artifact or production data file is
loaded by this test.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


MIRROR_ANCHOR = 6000.0

# (p1, p2, low, high, t1, t2); local index 1 is saved XAUUSD seg180.
REAL_180_198 = (
    (2689.15, 2713.50, 2689.15, 2713.50, "2025-01-20 03:13:00", "2025-01-20 08:53:00"),
    (2713.50, 2702.59, 2702.59, 2713.50, "2025-01-20 08:53:00", "2025-01-20 09:59:00"),
    (2702.59, 2712.23, 2702.59, 2712.23, "2025-01-20 09:59:00", "2025-01-20 13:13:00"),
    (2712.23, 2701.68, 2701.68, 2712.23, "2025-01-20 13:13:00", "2025-01-20 15:43:00"),
    (2701.68, 2711.81, 2701.68, 2711.81, "2025-01-20 15:43:00", "2025-01-20 16:19:00"),
    (2711.81, 2703.14, 2703.14, 2711.81, "2025-01-20 16:19:00", "2025-01-20 18:24:00"),
    (2703.14, 2710.88, 2703.14, 2710.88, "2025-01-20 18:24:00", "2025-01-20 21:00:00"),
    (2710.88, 2705.91, 2705.91, 2710.88, "2025-01-20 21:00:00", "2025-01-20 21:29:00"),
    (2705.91, 2728.97, 2705.91, 2728.97, "2025-01-20 21:29:00", "2025-01-21 07:07:00"),
    (2728.97, 2725.06, 2725.06, 2728.97, "2025-01-21 07:07:00", "2025-01-21 07:58:00"),
    (2725.06, 2729.16, 2725.06, 2729.16, "2025-01-21 07:58:00", "2025-01-21 08:21:00"),
    (2729.16, 2722.37, 2722.37, 2729.16, "2025-01-21 08:21:00", "2025-01-21 09:08:00"),
    (2722.37, 2732.63, 2722.37, 2732.63, "2025-01-21 09:08:00", "2025-01-21 09:42:00"),
    (2732.63, 2717.73, 2717.73, 2732.63, "2025-01-21 09:42:00", "2025-01-21 11:14:00"),
    (2717.73, 2723.75, 2717.73, 2723.75, "2025-01-21 11:14:00", "2025-01-21 12:26:00"),
    (2723.75, 2716.27, 2716.27, 2723.75, "2025-01-21 12:26:00", "2025-01-21 13:25:00"),
    (2716.27, 2729.77, 2716.27, 2729.77, "2025-01-21 13:25:00", "2025-01-21 15:20:00"),
    (2729.77, 2724.39, 2724.39, 2729.77, "2025-01-21 15:20:00", "2025-01-21 15:59:00"),
    (2724.39, 2739.32, 2724.39, 2739.32, "2025-01-21 15:59:00", "2025-01-21 17:01:00"),
)


def _rows(*, mirror: bool = False, touch: bool = False, unconfirmed: bool = False) -> list[dict]:
    table = [list(values) for values in REAL_180_198]
    if touch:
        # Gold seg194 high == ZD is the exact touching counterexample.
        table[14][3] = 2725.06
    rows = []
    for local_idx, (p1, p2, low, high, t1, t2) in enumerate(table, 1):
        if mirror:
            p1, p2, low, high = (
                MIRROR_ANCHOR - p1,
                MIRROR_ANCHOR - p2,
                MIRROR_ANCHOR - high,
                MIRROR_ANCHOR - low,
            )
        direction = "up" if p2 > p1 else "down"
        rows.append(
            {
                "idx": local_idx,
                "name": f"seg{local_idx}",
                "t1": t1,
                "t2": t2,
                "p1": p1,
                "p2": p2,
                "low": low,
                "high": high,
                "direction": direction,
                "dir": direction.upper(),
                "is_sure": not (unconfirmed and local_idx == 15),
                "source_level": "L0_input",
                "source_level_local_indices": [local_idx],
                "source_root_l0_segment_indices": [local_idx],
            }
        )
    return rows


def _classify(rows: list[dict]) -> dict:
    return _classify_recursive_level(
        rows,
        symbol="offline",
        level_name="L0",
        fixed_classification_head=True,
    )


def _unit(result: dict, start: int, end: int) -> dict:
    return next(
        unit
        for unit in result["payload"]["final_units"]
        if unit.get("start_seg_idx") == start and unit.get("end_seg_idx") == end
    )


def _assert_bsp(unit: dict, event_type: str, confirmation: int, cut: int, leave: int) -> None:
    assert unit["unit_type"] == "walk"
    assert unit["completion_state"] == "complete"
    assert unit["completion_confirming_seg_idx"] == confirmation
    witness = unit["completion_confirmation_witness"]
    assert witness["confirmation_channel"] == "reverse_third_bsp_completion"
    event = witness["third_bsp_event"]
    assert event["event_type"] == event_type
    assert event["cut_extreme_global_idx"] == cut
    assert event["leave_global_idx"] == leave
    assert event["confirm_global_idx"] == confirmation


def _assert_projection(result: dict, rows: list[dict], indices: list[int]) -> None:
    projected = {
        tuple(segment["source_level_local_indices"]): segment
        for segment in result["formal_next_segments"]
    }
    segment = projected[tuple(indices)]
    source = {row["idx"]: row for row in rows}
    assert segment["p1"] == source[indices[0]]["p1"]
    assert segment["p2"] == source[indices[-1]]["p2"]
    assert segment["low"] == min(source[idx]["low"] for idx in indices)
    assert segment["high"] == max(source[idx]["high"] for idx in indices)


@pytest.fixture(autouse=True)
def _rule_env(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def test_identical_prefix_replays_once_per_lane_and_rechecks_a_price_change(monkeypatch):
    from chan_recursive_engine.pipeline import confirmed_reverse_bsp_boundary as boundary
    from chan_recursive_engine.pipeline.classifier_candidate_graph_cache import use_classifier_candidate_graph_cache
    from chan_recursive_engine.pipeline.final_walk_audit import use_independent_audit_replay_cache

    rows = _rows()
    selected = _unit(_classify(rows[:15]), 1, 13)
    candidates = {0: [{"end_offset": 12, "third_bsp_events": selected["third_bsp_events"]}]}
    native = boundary._selected_at_event
    calls = []

    def counted(prefix, level, anchor, cold_scope):
        calls.append((level, prefix[-1]["idx"]))
        return native(prefix, level, anchor, cold_scope)

    monkeypatch.setattr(boundary, "_selected_at_event", counted)
    options = dict(window_start=0, level="L0", cold_scope=True, has_physical_suffix=False)
    with use_classifier_candidate_graph_cache(binding="test"), use_independent_audit_replay_cache(binding="test"):
        assert boundary.confirmed_reverse_bsp_cuts(rows, candidates, **options) == ((0, 13),)
        assert boundary.confirmed_reverse_bsp_cuts([dict(row) for row in rows], candidates, **options) == ((0, 13),)
        assert len(calls) == 1
        for _ in range(2):
            assert boundary.confirmed_reverse_bsp_cuts(rows, candidates, independent_replay=True, **options) == ((0, 13),)
        assert len(calls) == 2
        assert boundary.confirmed_reverse_bsp_cuts(_rows(touch=True), candidates, **options) == ()
        assert len(calls) == 3


@pytest.mark.parametrize(
    ("mirror", "first_event", "second_event"),
    [(False, "third_sell", "third_buy"), (True, "third_buy", "third_sell")],
)
def test_confirmed_reverse_bsp_cut_survives_194_197_198(
    mirror: bool, first_event: str, second_event: str,
) -> None:
    """Local 15/18/19 are the saved 194/197/198 prefixes."""
    rows = _rows(mirror=mirror)

    at_194 = _classify(rows[:15])
    _assert_bsp(_unit(at_194, 1, 13), first_event, 15, 13, 14)
    assert _unit(at_194, 14, 15)["unit_type"] == "boundary_pending"
    _assert_projection(at_194, rows[:15], list(range(1, 14)))

    at_197 = _classify(rows[:18])
    _assert_bsp(_unit(at_197, 1, 13), first_event, 15, 13, 14)
    _assert_bsp(_unit(at_197, 14, 16), second_event, 18, 16, 17)
    assert _unit(at_197, 17, 18)["unit_type"] == "boundary_pending"
    _assert_projection(at_197, rows[:18], list(range(1, 14)))
    _assert_projection(at_197, rows[:18], list(range(14, 17)))
    assert audit_final_same_level_walks(at_197["payload"])["fail_count"] == 0

    at_198 = _classify(rows)
    _assert_bsp(_unit(at_198, 1, 13), first_event, 15, 13, 14)
    _assert_bsp(_unit(at_198, 14, 16), second_event, 18, 16, 17)
    pending = _unit(at_198, 17, 19)
    assert pending["unit_type"] == "boundary_pending"
    assert pending["completion_state"] == "forming"
    _assert_projection(at_198, rows, list(range(1, 14)))
    _assert_projection(at_198, rows, list(range(14, 17)))


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("change", ["touch", "unconfirmed"])
def test_touch_or_unconfirmed_confirmation_does_not_cut(mirror: bool, change: str) -> None:
    rows = _rows(mirror=mirror, touch=change == "touch", unconfirmed=change == "unconfirmed")
    result = _classify(rows[:15])
    assert not any(
        unit.get("completion_confirming_seg_idx") == 15
        and (unit.get("completion_confirmation_witness") or {}).get("confirmation_channel")
        == "reverse_third_bsp_completion"
        for unit in result["payload"]["final_units"]
    )
    pending = _unit(result, 1, 15)
    assert pending["unit_type"] == "boundary_pending"
    if change == "touch":
        assert pending["completion_state"] == "forming"
    assert tuple(range(1, 14)) not in {
        tuple(segment["source_level_local_indices"])
        for segment in result["formal_next_segments"]
    }


def test_confirmed_history_survives_an_unconfirmed_physical_tail(monkeypatch) -> None:
    fixture = Path(__file__).with_name("fixtures") / "ver9_xauusd_l0.json"
    rows = json.loads(fixture.read_bytes())["segments"][:230]
    rows[-1]["is_sure"] = False
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")

    with use_cold_full_initialization(enabled=True):
        result = _classify_recursive_level(rows, symbol="offline", level_name="L0")

    _assert_bsp(_unit(result, 180, 192), "third_sell", 194, 192, 193)
    _assert_projection(result, rows, list(range(180, 193)))
    _assert_projection(result, rows, list(range(193, 196)))
    assert _unit(result, 224, 230)["is_sure"] is False
    assert all(230 not in line["source_level_local_indices"] for line in result["formal_next_segments"])


def test_confirmed_bsp_barrier_rebuilds_only_missing_v66_connector() -> None:
    fixture = Path(__file__).with_name("fixtures") / "ver9_xauusd_l0.json"
    rows = json.loads(fixture.read_bytes())["segments"][1966:2130]

    with use_cold_full_initialization(enabled=True):
        result = _classify_recursive_level(
            rows,
            symbol="offline",
            level_name="L0",
            fixed_classification_head=True,
        )

    units = result["payload"]["final_units"]
    actual = [
        (
            unit["start_seg_idx"],
            unit["end_seg_idx"],
            unit["unit_type"],
            unit.get("direction"),
            (unit.get("completion_confirmation_witness") or {}).get(
                "confirmation_channel"
            ),
        )
        for unit in units
        if unit["end_seg_idx"] >= 2113
    ]
    assert actual == [
        (
            2113,
            2117,
            "walk",
            "down",
            "unabsorbable_continuation_successor_completion",
        ),
        (2118, 2120, "walk", "up", "immediate_strict_reverse"),
        (2121, 2125, "walk", "down", "reverse_third_bsp_completion"),
        (2126, 2130, "boundary_pending", "up", None),
    ]
    connector = _unit(result, 2113, 2117)
    witness = connector["completion_confirmation_witness"]
    assert witness["successor_proof_kind"] == "confirmed_reverse_completion_chain"
    assert witness["reverse_structure_range"] == [2118, 2120]
    assert witness["confirmation_effective_seg_idx"] == 2120
    assert witness["boundary_decision_asof_seg_idx"] == 2130
    protected = _unit(result, 2121, 2125)
    event = protected["completion_confirmation_witness"]["third_bsp_event"]
    assert event["event_type"] == "third_buy"
    assert event["center_core_global_indices"] == [2122, 2123, 2124]
    assert event["confirm_global_idx"] == 2127
    assert audit_final_same_level_walks(result["payload"])["fail_count"] == 0
