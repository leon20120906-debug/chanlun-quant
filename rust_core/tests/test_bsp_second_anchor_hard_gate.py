"""Targeted regressions for the 2B/2S first-extreme hard gate.

The event identities and L1 triplets below come from the receipt-bound saved
US-oil V33 run dated 2026-10-09.  Only the small event snapshot is read at
test time; the triplets are copied from its authoritative sidepath-full L1
stream so this regression does not parse the 173 MB bundle on every run.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "rust_core" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

OIL_SNAPSHOT = (
    ROOT
    / "review"
    / "mt5_remaining17_20261010"
    / "snapshots"
    / "美国原油_-_现货__KL_TYPE_K_1M.json"
)


def _row(
    idx: int,
    direction: str,
    p1: float,
    p2: float,
    low: float,
    high: float,
    roots: list[int],
    t1: str,
    t2: str,
) -> dict:
    return {
        "idx": idx,
        "direction": direction,
        "dir": direction.upper(),
        "p1": p1,
        "p2": p2,
        "low": low,
        "high": high,
        "t1": t1,
        "t2": t2,
        "is_sure": True,
        "source_root_l0_segment_indices": roots,
    }


# Receipt-bound V33 L1 rows for the saved oil 2B, 2S, and valid 2S.
OIL_TRIPLETS = {
    "bsp_4f8a4f6acd6d33d989df440745a7929f": [
        _row(32, "down", 74.99, 71.89, 71.89, 74.99, list(range(199, 206)), "2025-02-03 01:01:00", "2025-02-03 17:27:00"),
        _row(33, "up", 71.89, 72.265, 71.89, 73.02, list(range(206, 209)), "2025-02-03 17:27:00", "2025-02-04 05:23:00"),
        _row(34, "down", 72.265, 70.485, 70.485, 72.265, list(range(209, 214)), "2025-02-04 05:23:00", "2025-02-04 16:23:00"),
    ],
    "bsp_dd75bd9762ab853aa9142eb54b4720f5": [
        _row(137, "up", 64.16, 68.597, 64.16, 68.597, list(range(984, 991)), "2025-06-11 12:15:00", "2025-06-12 01:00:00"),
        _row(138, "down", 68.597, 66.107, 66.107, 68.597, list(range(991, 996)), "2025-06-12 01:00:00", "2025-06-12 14:38:00"),
        _row(139, "up", 66.107, 76.84, 66.107, 76.84, list(range(996, 999)), "2025-06-12 14:38:00", "2025-06-13 05:43:00"),
    ],
    "bsp_b93d7cea329769ede5347b1441b2ae98": [
        _row(15, "up", 76.394, 79.914, 76.394, 79.914, list(range(90, 93)), "2025-01-15 11:30:00", "2025-01-15 22:11:00"),
        _row(16, "down", 79.914, 76.761, 76.761, 79.914, list(range(93, 100)), "2025-01-15 22:11:00", "2025-01-16 18:41:00"),
        _row(17, "up", 76.761, 78.529, 76.761, 78.529, list(range(100, 105)), "2025-01-16 18:41:00", "2025-01-17 10:41:00"),
    ],
}

# Minimal authoritative L0 source copied from the same receipt-bound bundle.
# Each tuple is (root, t1, p1, t2, p2, direction).  The detector test
# independently recomputes every first/departure/return fingerprint and checks
# it against the saved event before exercising detection.
OIL_L0_SOURCE = [
    (90, "2025-01-15 11:30:00", 76.394, "2025-01-15 17:23:00", 78.314, "up"),
    (91, "2025-01-15 17:23:00", 78.314, "2025-01-15 18:00:00", 77.764, "down"),
    (92, "2025-01-15 18:00:00", 77.764, "2025-01-15 22:11:00", 79.914, "up"),
    (93, "2025-01-15 22:11:00", 79.914, "2025-01-16 01:12:00", 79.161, "down"),
    (94, "2025-01-16 01:12:00", 79.161, "2025-01-16 03:06:00", 79.471, "up"),
    (95, "2025-01-16 03:06:00", 79.471, "2025-01-16 04:23:00", 78.981, "down"),
    (96, "2025-01-16 04:23:00", 78.981, "2025-01-16 05:47:00", 79.431, "up"),
    (97, "2025-01-16 05:47:00", 79.431, "2025-01-16 14:01:00", 77.891, "down"),
    (98, "2025-01-16 14:01:00", 77.891, "2025-01-16 16:25:00", 78.851, "up"),
    (99, "2025-01-16 16:25:00", 78.851, "2025-01-16 18:41:00", 76.761, "down"),
    (100, "2025-01-16 18:41:00", 76.761, "2025-01-16 20:01:00", 77.991, "up"),
    (101, "2025-01-16 20:01:00", 77.991, "2025-01-16 21:07:00", 77.081, "down"),
    (102, "2025-01-16 21:07:00", 77.081, "2025-01-17 07:24:00", 78.509, "up"),
    (103, "2025-01-17 07:24:00", 78.509, "2025-01-17 09:03:00", 78.059, "down"),
    (104, "2025-01-17 09:03:00", 78.059, "2025-01-17 10:41:00", 78.529, "up"),
    (199, "2025-02-03 01:01:00", 74.99, "2025-02-03 04:55:00", 73.31, "down"),
    (200, "2025-02-03 04:55:00", 73.31, "2025-02-03 07:15:00", 73.79, "up"),
    (201, "2025-02-03 07:15:00", 73.79, "2025-02-03 09:00:00", 73.66, "down"),
    (202, "2025-02-03 09:00:00", 73.66, "2025-02-03 13:58:00", 74.39, "up"),
    (203, "2025-02-03 13:58:00", 74.39, "2025-02-03 15:24:00", 73.68, "down"),
    (204, "2025-02-03 15:24:00", 73.68, "2025-02-03 16:02:00", 74.59, "up"),
    (205, "2025-02-03 16:02:00", 74.59, "2025-02-03 17:27:00", 71.89, "down"),
    (206, "2025-02-03 17:27:00", 71.89, "2025-02-03 21:29:00", 73.02, "up"),
    (207, "2025-02-03 21:29:00", 73.02, "2025-02-04 03:01:00", 71.975, "down"),
    (208, "2025-02-04 03:01:00", 71.975, "2025-02-04 05:23:00", 72.265, "up"),
    (209, "2025-02-04 05:23:00", 72.265, "2025-02-04 07:08:00", 71.615, "down"),
    (210, "2025-02-04 07:08:00", 71.615, "2025-02-04 07:30:00", 71.955, "up"),
    (211, "2025-02-04 07:30:00", 71.955, "2025-02-04 10:59:00", 71.345, "down"),
    (212, "2025-02-04 10:59:00", 71.345, "2025-02-04 12:55:00", 71.865, "up"),
    (213, "2025-02-04 12:55:00", 71.865, "2025-02-04 16:23:00", 70.485, "down"),
    (984, "2025-06-11 12:15:00", 64.16, "2025-06-11 15:55:00", 65.96, "up"),
    (985, "2025-06-11 15:55:00", 65.96, "2025-06-11 16:37:00", 65.5, "down"),
    (986, "2025-06-11 16:37:00", 65.5, "2025-06-11 17:18:00", 66.12, "up"),
    (987, "2025-06-11 17:18:00", 66.12, "2025-06-11 18:12:00", 65.49, "down"),
    (988, "2025-06-11 18:12:00", 65.49, "2025-06-11 21:27:00", 67.85, "up"),
    (989, "2025-06-11 21:27:00", 67.85, "2025-06-11 22:40:00", 67.2, "down"),
    (990, "2025-06-11 22:40:00", 67.2, "2025-06-12 01:00:00", 68.597, "up"),
    (991, "2025-06-12 01:00:00", 68.597, "2025-06-12 04:48:00", 67.097, "down"),
    (992, "2025-06-12 04:48:00", 67.097, "2025-06-12 07:20:00", 67.357, "up"),
    (993, "2025-06-12 07:20:00", 67.357, "2025-06-12 09:23:00", 67.007, "down"),
    (994, "2025-06-12 09:23:00", 67.007, "2025-06-12 10:00:00", 67.187, "up"),
    (995, "2025-06-12 10:00:00", 67.187, "2025-06-12 14:38:00", 66.107, "down"),
    (996, "2025-06-12 14:38:00", 66.107, "2025-06-12 17:04:00", 67.087, "up"),
    (997, "2025-06-12 17:04:00", 67.087, "2025-06-12 17:24:00", 66.857, "down"),
    (998, "2025-06-12 17:24:00", 66.857, "2025-06-13 05:43:00", 76.84, "up"),
]


def _l0_rows_for_triplet(rows: list[dict]) -> list[dict]:
    wanted = {
        root
        for row in rows
        for root in row["source_root_l0_segment_indices"]
    }
    return [
        {
            "idx": root,
            "t1": t1,
            "p1": p1,
            "t2": t2,
            "p2": p2,
            "direction": direction,
            "is_sure": True,
            "source_root_l0_segment_indices": [root],
        }
        for root, t1, p1, t2, p2, direction in OIL_L0_SOURCE
        if root in wanted
    ]


@pytest.fixture(scope="module")
def oil_events() -> dict[str, dict]:
    payload = json.loads(OIL_SNAPSHOT.read_text(encoding="utf-8"))
    events = payload["events"]["historical_morphology_events"]
    wanted = set(OIL_TRIPLETS)
    selected = {row["event_id"]: row for row in events if row.get("event_id") in wanted}
    assert set(selected) == wanted
    return selected


def _as_current(event: dict) -> dict:
    current = deepcopy(event)
    current["analysis_state"] = current["state"] = "NESTING_CONFIRMED"
    current["locator_confirmation"] = {
        "status": "CONFIRMED",
        "is_current_snapshot_tail": True,
        "confirmation_id": "targeted-real-oil-replay",
    }
    current["formal_bsp"] = False
    return current


@pytest.mark.parametrize(
    ("event_id", "expected_count"),
    [
        ("bsp_4f8a4f6acd6d33d989df440745a7929f", 0),
        ("bsp_dd75bd9762ab853aa9142eb54b4720f5", 0),
        ("bsp_b93d7cea329769ede5347b1441b2ae98", 1),
    ],
)
def test_detector_replays_saved_oil_source_and_filters_anchor_breaks(
    oil_events: dict[str, dict],
    event_id: str,
    expected_count: int,
) -> None:
    from chan_bsp.events import source_fingerprint
    from chan_bsp.second_class import detect_second_class_events

    payload = json.loads(OIL_SNAPSHOT.read_text(encoding="utf-8"))
    historical = payload["events"]["historical_morphology_events"]
    second = oil_events[event_id]
    anchor_id = second["anchor_first_event"]["event_id"]
    first_matches = [row for row in historical if row.get("event_id") == anchor_id]
    assert len(first_matches) == 1
    first = first_matches[0]

    l1_rows = deepcopy(OIL_TRIPLETS[event_id])
    l0_rows = _l0_rows_for_triplet(l1_rows)
    l0_by_root = {
        row["source_root_l0_segment_indices"][0]: row for row in l0_rows
    }
    expected_fingerprints = [
        second["anchor_first_event"]["critical_source_fingerprint"],
        second["departure_leg"]["source_fingerprint"],
        second["critical_leg"]["source_fingerprint"],
    ]
    actual_fingerprints = [
        source_fingerprint(
            [l0_by_root[root] for root in row["source_root_l0_segment_indices"]]
        )
        for row in l1_rows
    ]
    assert actual_fingerprints == expected_fingerprints

    cutoff = max(l0_by_root)
    detected = detect_second_class_events(
        symbol="美国原油 - 现货.",
        base_level="1M",
        target_level="L1",
        levels={
            "L0": {"segments": l0_rows},
            "L1": {"segments": l1_rows},
        },
        first_class_events=[first],
        as_of_root_l0_idx=cutoff,
        input_snapshot_mode="current_live_snapshot",
        structure_manifest_revision="saved-oil-targeted-replay",
        algorithm_revision="saved-oil-targeted-replay",
        level_revision="saved-oil-targeted-replay",
        snapshot_revision="saved-oil-targeted-replay",
    )

    assert len(detected) == expected_count
    if expected_count:
        assert detected[0]["event_id"] == event_id
        assert detected[0]["quality"] == {
            "holds_first_extreme": True,
            "classification_effect": "hard_structural_validity_gate",
        }


@pytest.mark.parametrize(
    ("event_id", "side", "first_extreme", "return_extreme"),
    [
        ("bsp_4f8a4f6acd6d33d989df440745a7929f", "buy", 71.89, 70.485),
        ("bsp_dd75bd9762ab853aa9142eb54b4720f5", "sell", 68.597, 76.84),
    ],
)
def test_saved_oil_broken_2b_2s_are_hard_invalidated(
    oil_events: dict[str, dict],
    event_id: str,
    side: str,
    first_extreme: float,
    return_extreme: float,
) -> None:
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    event = _as_current(oil_events[event_id])
    assert event["side"] == side
    assert event["structural_candidate"]["first_extreme"] == first_extreme
    assert event["structural_candidate"]["return_extreme"] == return_extreme
    # A forged legacy quality flag cannot bypass actual saved geometry.
    event["quality"] = {"holds_first_extreme": True}

    result = trigger_confirmed_bsp_event(
        event=event,
        levels={"L1": {"segments": deepcopy(OIL_TRIPLETS[event_id])}},
        as_of_root_l0_idx=max(event["critical_leg"]["root_l0_segment_indices"]),
        decision_revision="second-anchor-hard-gate-test-v1",
        max_context_level="L1",
    )

    assert result["analysis_state"] == result["state"] == "INVALIDATED"
    assert result["trigger"]["status"] == "BLOCKED"
    assert result["delivery"]["status"] == "BLOCKED"
    assert result["execution_authorization"]["status"] == "BLOCKED"
    assert result["formal_bsp"] is False
    assert result["execution_allowed"] is False
    from chan_bsp.online.observers import observe_event_state
    assert observe_event_state(result) == "CANCELLED"


def test_saved_oil_unbroken_second_sell_still_triggers(oil_events: dict[str, dict]) -> None:
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    event_id = "bsp_b93d7cea329769ede5347b1441b2ae98"
    event = _as_current(oil_events[event_id])
    assert event["side"] == "sell"
    assert event["structural_candidate"]["first_extreme"] == 79.914
    assert event["structural_candidate"]["return_extreme"] == 78.529
    # Numeric authoritative evidence wins over a stale false quality flag.
    event["quality"] = {"holds_first_extreme": False}

    result = trigger_confirmed_bsp_event(
        event=event,
        levels={"L1": {"segments": deepcopy(OIL_TRIPLETS[event_id])}},
        as_of_root_l0_idx=104,
        decision_revision="second-anchor-hard-gate-test-v1",
        max_context_level="L1",
    )

    assert result["analysis_state"] == "TRIGGERED"
    assert result["trigger"]["status"] == "TRIGGERED"
    assert result["trigger"]["score_breakdown"]["setup_quality_adjustment"] == 0


def test_hard_invalidated_second_hypothesis_is_a_permanent_tombstone():
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator
    from test_bsp_online_orchestrator import _event, _bundle, _clock, _as_ready
    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    waiting = _event(bsp_code="2B", family="second", current_tail=True)
    observer.observe(event_bundle=_bundle(waiting, snapshot_revision="sha256:snapshot-1"), clock=_clock(1, 4))
    invalidated = deepcopy(waiting)
    invalidated.update(state="INVALIDATED", analysis_state="INVALIDATED", event_revision="invalidated")
    invalidated['invalidation'] = {'reason': 'second_class_first_extreme_strictly_broken'}
    cancelled = observer.observe(event_bundle=_bundle(invalidated, snapshot_revision="sha256:snapshot-2"), clock=_clock(2, 5))
    assert not cancelled['open_setups'] and not cancelled['outbox']
    assert cancelled['signal_journal'][-1]['to_state'] == 'CANCELLED'
    assert cancelled['signal_journal'][-1]['reason'] == 'second_class_first_extreme_strictly_broken'
    ready = _as_ready(waiting, confirmed_at="2026-01-01 09:06:00")
    ready['event_revision'] = 'newer-ready-revision'
    resumed = observer.observe(event_bundle=_bundle(ready, snapshot_revision="sha256:snapshot-3"), clock=_clock(3, 6))
    assert not resumed['outbox'] and not resumed['open_setups']
    assert resumed['signal_journal'][-1]['to_state'] == 'CANCELLED'


def test_equal_anchor_is_allowed_but_missing_anchor_fails_closed(
    oil_events: dict[str, dict],
) -> None:
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    event_id = "bsp_b93d7cea329769ede5347b1441b2ae98"
    rows = deepcopy(OIL_TRIPLETS[event_id])
    event = _as_current(oil_events[event_id])
    first = float(event["structural_candidate"]["first_extreme"])
    rows[-1].update({"p2": first, "high": first})
    event["structural_candidate"]["return_extreme"] = first
    event["event_price"] = first

    equal_result = trigger_confirmed_bsp_event(
        event=event,
        levels={"L1": {"segments": rows}},
        as_of_root_l0_idx=104,
        decision_revision="second-anchor-hard-gate-test-v1",
        max_context_level="L1",
    )
    assert equal_result["analysis_state"] == "TRIGGERED"

    missing = _as_current(oil_events[event_id])
    missing["anchor_first_event"].pop("first_extreme", None)
    missing_result = trigger_confirmed_bsp_event(
        event=missing,
        levels={"L1": {"segments": deepcopy(OIL_TRIPLETS[event_id])}},
        as_of_root_l0_idx=104,
        decision_revision="second-anchor-hard-gate-test-v1",
        max_context_level="L1",
    )
    assert missing_result["analysis_state"] == "INVALIDATED"
    assert missing_result["trigger"]["reason"] == (
        "second_class_anchor_extreme_evidence_missing_or_inconsistent"
    )


@pytest.mark.parametrize(
    ("side", "first_extreme", "return_extreme", "passed"),
    [
        ("buy", 71.89, 70.485, False),
        ("sell", 68.597, 76.84, False),
        ("sell", 79.914, 78.529, True),
        ("buy", 71.89, 71.89, True),
        ("sell", 68.597, 68.597, True),
        ("buy", None, 71.89, False),
        ("sell", 68.597, float("nan"), False),
    ],
)
def test_detector_shared_extreme_gate_is_strict_and_fail_closed(
    side: str,
    first_extreme: float | None,
    return_extreme: float,
    passed: bool,
) -> None:
    from chan_bsp.second_class import _second_class_extreme_gate

    result = _second_class_extreme_gate(
        side=side,
        first_extreme=first_extreme,
        return_extreme=return_extreme,
    )
    assert result["passed"] is passed


def test_prospective_tail_break_is_rejected_before_locator(monkeypatch: pytest.MonkeyPatch) -> None:
    from chan_bsp.events import source_fingerprint
    from chan_bsp.online import second_class_observer as observer

    anchor_row, departure_row, return_row = deepcopy(
        OIL_TRIPLETS["bsp_4f8a4f6acd6d33d989df440745a7929f"]
    )
    l0_rows = []
    for root in range(199, 214):
        l0_rows.append(
            {
                "idx": root,
                "direction": "down" if root % 2 else "up",
                "p1": float(root),
                "p2": float(root) + 0.1,
                "t1": f"root-{root}-start",
                "t2": f"root-{root}-end",
                "is_sure": True,
                "source_root_l0_segment_indices": [root],
            }
        )
    by_root = {row["idx"]: row for row in l0_rows}
    anchor_fp = source_fingerprint(
        [by_root[root] for root in anchor_row["source_root_l0_segment_indices"]]
    )
    tail = {
        "tail_id": "saved-oil-broken-2b-tail",
        "tail_revision": "saved-oil-broken-2b-tail-rev",
        "direction": "down",
        "t1": departure_row["t2"],
        "t2": return_row["t2"],
        "p1": departure_row["p2"],
        "p2": return_row["p2"],
        "low": 70.485,
        "high": return_row["high"],
        "source_level_local_indices": list(range(209, 214)),
        "root_l0_segment_indices": list(range(209, 214)),
        "source_fingerprint": "saved-oil-return-tail-fingerprint",
    }
    anchor = {
        "event_id": "saved-oil-causal-anchor",
        "event_revision": "saved-oil-causal-anchor-rev",
        "side": "buy",
        "as_of": {"root_l0_idx": 208},
        "critical_leg": {"source_fingerprint": anchor_fp},
    }
    ledger = [{"event": anchor}]
    bundle = {
        "levels": {
            "L0": {"segments": l0_rows},
            "L1": {"segments": [anchor_row, departure_row]},
        }
    }

    monkeypatch.setattr(observer, "project_active_l1_tail", lambda **_: tail)
    monkeypatch.setattr(
        observer,
        "validate_realtime_l0_trend_turn_anchor_current_structure",
        lambda *_, **__: (True, ""),
    )

    def locator_must_not_run(**_: object) -> dict:
        raise AssertionError("broken second-class tail reached the L0 locator")

    monkeypatch.setattr(observer, "strict_tail_l0_divergence_evidence", locator_must_not_run)

    events = observer.observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[],
        symbol="美国原油 - 现货.",
        base_level="1M",
        as_of_root_l0_idx=213,
        snapshot_revision="saved-oil-targeted-replay",
        l0_macd_metrics_by_idx={209: {"available": True}},
        l0_trend_turn_anchor_ledger=ledger,
    )
    assert events == []

