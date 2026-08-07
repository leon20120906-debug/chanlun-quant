from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _segment(
    idx: int,
    *,
    roots: list[int],
    t1: str,
    t2: str,
    p1: float = 100.0,
    p2: float = 110.0,
) -> dict:
    return {
        "idx": idx,
        "name": f"seg-{idx}",
        "direction": "up" if p2 >= p1 else "down",
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "t1": t1,
        "t2": t2,
        "is_sure": True,
        "source_root_l0_segment_indices": roots,
    }


def _fixture(*, close: float = 105.0) -> dict:
    l0 = [
        _segment(
            root,
            roots=[root],
            t1=f"2026-01-01 09:{root - 1:02d}:00",
            t2=f"2026-01-01 09:{root:02d}:00",
            p1=100.0 + root,
            p2=101.0 + root,
        )
        for root in range(1, 10)
    ]
    l1 = [
        _segment(
            10,
            roots=[1, 2, 3],
            t1="2026-01-01 09:00:00",
            t2="2026-01-01 09:03:00",
            p1=95.0,
            p2=110.0,
        ),
        _segment(
            11,
            roots=[4, 5, 6],
            t1="2026-01-01 09:03:00",
            t2="2026-01-01 09:06:00",
            p1=110.0,
            p2=100.0,
        ),
        _segment(
            12,
            roots=[7, 8, 9],
            t1="2026-01-01 09:06:00",
            t2="2026-01-01 09:09:00",
            p1=100.0,
            p2=115.0,
        ),
    ]
    l2 = [
        _segment(
            20,
            roots=list(range(1, 10)),
            t1="2026-01-01 09:00:00",
            t2="2026-01-01 09:09:00",
            p1=95.0,
            p2=115.0,
        )
    ]
    center = {
        "center_id": 7,
        "parent_level": "L2",
        "parent_segment_idx": 20,
        "start_seg_idx": 10,
        "end_seg_idx": 12,
        "core_segment_indices": [10, 11, 12],
        "segment_indices": [10, 11, 12],
        "zd": 100.0,
        "zg": 110.0,
        "dd": 95.0,
        "gg": 115.0,
        "lifecycle_state": "LEFT_INSIDE_PARENT",
        "eligible_for_leave_based_bsp": True,
        "is_sure": True,
        "is_live_tail": False,
    }
    return {
        "levels": {
            "L0": {"segments": l0},
            "L1": {"segments": l1},
            "L2": {"segments": l2},
        },
        "centers": {"L1": [center]},
        "klines": [
            {
                "time": "2026-01-01 09:09:00",
                "open": close,
                "high": close,
                "low": close,
                "close": close,
            }
        ],
    }


def _build(
    fixture: dict,
    *,
    formal_events: list[dict] | None = None,
    historical_events: list[dict] | None = None,
    prospective: list[dict] | None = None,
) -> dict:
    from chan_bsp.market_structure_snapshot import (
        build_current_l1_structure_snapshot,
    )

    return build_current_l1_structure_snapshot(
        symbol="XAUUSD",
        base_level="1M",
        levels=fixture["levels"],
        centers_by_level=fixture["centers"],
        proven_closed_klines=fixture["klines"],
        as_of_root_l0_idx=9,
        snapshot_revision="sha256:structure",
        manifest_revision="sha256:manifest",
        generation_revision="sha256:generation",
        formal_events=formal_events or [],
        historical_morphology_events=historical_events or [],
        prospective_tail_setups=prospective or [],
        execution_policy={
            "status": "BLOCKED",
            "semantic_equivalence_status": "UNPROVEN",
            "ea_export_allowed": False,
        },
    )


def _snapshot_binding() -> dict:
    return {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "as_of_root_l0_idx": 9,
        "as_of": {
            "root_l0_idx": 9,
            "verified": True,
            "snapshot_revision": "sha256:structure",
        },
        "revisions": {"snapshot_revision": "sha256:structure"},
    }


@pytest.mark.parametrize(
    ("close", "position", "touching", "state"),
    [
        (111.0, "ABOVE_CENTER", "", "ABOVE_CENTER_WITHOUT_THIRD_BUY"),
        (110.0, "INSIDE_CENTER", "ZG", "INSIDE_CENTER_EXTENSION"),
        (105.0, "INSIDE_CENTER", "", "INSIDE_CENTER_EXTENSION"),
        (100.0, "INSIDE_CENTER", "ZD", "INSIDE_CENTER_EXTENSION"),
        (99.0, "BELOW_CENTER", "", "BELOW_CENTER_WITHOUT_THIRD_SELL"),
    ],
)
def test_snapshot_classifies_latest_closed_price_with_inclusive_center_boundaries(
    close: float,
    position: str,
    touching: str,
    state: str,
) -> None:
    snapshot = _build(_fixture(close=close))

    assert snapshot["status"] == "ok"
    assert snapshot["rules_revision"] == (
        "chan-l1-market-structure-lesson20-21-49-v1"
    )
    assert snapshot["as_of"]["close"] == close
    assert snapshot["as_of"]["bar_open_time"] == "2026-01-01 09:09:00"
    assert snapshot["as_of"]["bar_close_time"] == "2026-01-01 09:10:00"
    assert snapshot["price_position"]["code"] == position
    assert snapshot["price_position"]["touching_boundary"] == touching
    assert snapshot["chan_state"]["code"] == state
    assert snapshot["decision"]["entry_authorized"] is False
    assert snapshot["decision"]["action"] == "WAIT"


@pytest.mark.parametrize(
    ("close", "bsp_code", "expected_state"),
    [
        (111.0, "3B", "ABOVE_CENTER_AFTER_THIRD_BUY"),
        (99.0, "3S", "BELOW_CENTER_AFTER_THIRD_SELL"),
    ],
)
def test_snapshot_binds_confirmed_third_point_to_exact_reference_center(
    close: float,
    bsp_code: str,
    expected_state: str,
) -> None:
    fixture = _fixture(close=close)
    without_event = _build(fixture)
    fingerprint = without_event["reference_center"]["content_fingerprint"]
    event = {
        **_snapshot_binding(),
        "schema_version": "chan_bsp_event_v1",
        "event_id": f"event-{bsp_code}",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": bsp_code,
        "event_time": "2026-01-01 09:09:00",
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
        "center": {
            "center_id": 999,
            "content_fingerprint": fingerprint,
            "zd": 100.0,
            "zg": 110.0,
        },
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
        },
    }

    snapshot = _build(fixture, historical_events=[event])

    side_key = "third_buy" if bsp_code == "3B" else "third_sell"
    assert snapshot["third_point_status"][side_key]["project_state"] == (
        "PROJECT_STRUCTURAL_CONFIRMED"
    )
    assert snapshot["third_point_status"][side_key][
        "original_text_qualification"
    ] == "UNPROVEN_ENGINEERING_MAPPING"
    assert snapshot["chan_state"]["code"] == expected_state
    assert snapshot["decision"]["entry_authorized"] is False

    old_center_event = deepcopy(event)
    old_center_event["event_id"] = "old-center"
    old_center_event["center"]["content_fingerprint"] = "center_old"
    not_matched = _build(fixture, historical_events=[old_center_event])
    assert not_matched["third_point_status"][side_key]["project_state"] == "ABSENT"
    assert not_matched["chan_state"]["code"] != expected_state


def test_boundary_position_is_independent_from_third_buy_event() -> None:
    fixture = _fixture(close=110.0)
    fingerprint = _build(fixture)["reference_center"]["content_fingerprint"]
    event = {
        **_snapshot_binding(),
        "schema_version": "chan_bsp_event_v1",
        "event_id": "third-buy-at-boundary",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": "3B",
        "event_time": "2026-01-01 09:09:00",
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
        "center": {"content_fingerprint": fingerprint},
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
        },
    }

    snapshot = _build(fixture, historical_events=[event])

    assert snapshot["price_position"]["code"] == "INSIDE_CENTER"
    assert snapshot["price_position"]["touching_boundary"] == "ZG"
    assert snapshot["third_point_status"]["third_buy"]["project_state"] == (
        "PROJECT_STRUCTURAL_CONFIRMED"
    )
    assert snapshot["chan_state"]["code"] == "INSIDE_CENTER_EXTENSION"


def test_prospective_tail_is_watch_only_and_never_confirmed() -> None:
    fixture = _fixture(close=111.0)
    fingerprint = _build(fixture)["reference_center"]["content_fingerprint"]
    prospective = {
        **_snapshot_binding(),
        "event_id": "watch-3b",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": "3B",
        "event_time": "2026-01-01 09:09:00",
        "is_prospective": True,
        "center": {"content_fingerprint": fingerprint},
    }

    snapshot = _build(fixture, prospective=[prospective])

    assert snapshot["third_point_status"]["third_buy"]["project_state"] == "WATCH"
    assert snapshot["chan_state"]["code"] == "ABOVE_CENTER_WITHOUT_THIRD_BUY"
    assert snapshot["decision"]["entry_authorized"] is False


def test_snapshot_keeps_confirmed_parent_boundary_center_but_excludes_live_tail() -> None:
    fixture = _fixture()
    fixture["centers"]["L1"][0].update(
        {
            "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
            "eligible_for_leave_based_bsp": False,
        }
    )
    boundary = _build(fixture)
    assert boundary["status"] == "ok"
    assert boundary["reference_center"]["third_class_reference_eligible"] is False

    fixture["centers"]["L1"][0].update(
        {
            "lifecycle_state": "LIVE_TAIL_OPEN",
            "is_sure": False,
            "is_live_tail": True,
        }
    )
    live = _build(fixture)
    assert live["status"] == "no_confirmed_center"
    assert live["reference_center"] is None
    assert live["decision"]["action"] == "REASSESS"


def test_snapshot_fails_closed_when_center_members_are_after_prefix_cutoff() -> None:
    fixture = _fixture()
    fixture["levels"]["L1"]["segments"][-1][
        "source_root_l0_segment_indices"
    ] = [7, 8, 10]

    snapshot = _build(fixture)

    assert snapshot["status"] == "no_confirmed_center"
    assert snapshot["diagnostics"]["rejected_center_count"] == 1
    assert snapshot["decision"]["entry_authorized"] is False


def test_snapshot_revision_changes_with_closed_price_without_structure_change() -> None:
    left = _build(_fixture(close=105.0))
    right = _build(_fixture(close=106.0))

    assert left["as_of"]["source_structure_snapshot_revision"] == right["as_of"][
        "source_structure_snapshot_revision"
    ]
    assert left["snapshot_revision"] != right["snapshot_revision"]


def test_snapshot_revision_ignores_volatile_delivery_provenance() -> None:
    from chan_bsp.market_structure_snapshot import (
        build_current_l1_structure_snapshot,
    )

    fixture = _fixture(close=105.0)
    common = {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "levels": fixture["levels"],
        "centers_by_level": fixture["centers"],
        "proven_closed_klines": fixture["klines"],
        "as_of_root_l0_idx": 9,
        "snapshot_revision": "sha256:structure",
    }
    left = build_current_l1_structure_snapshot(
        **common,
        manifest_revision="sha256:manifest-run-1",
        generation_revision="sha256:generation-run-1",
    )
    right = build_current_l1_structure_snapshot(
        **common,
        manifest_revision="sha256:manifest-run-2",
        generation_revision="sha256:generation-run-2",
    )

    assert left["as_of"]["manifest_revision"] != right["as_of"][
        "manifest_revision"
    ]
    assert left["snapshot_revision"] == right["snapshot_revision"]


def test_snapshot_ignores_future_third_event_outside_current_prefix() -> None:
    fixture = _fixture(close=111.0)
    baseline = _build(fixture)
    fingerprint = baseline["reference_center"]["content_fingerprint"]
    future = {
        **_snapshot_binding(),
        "schema_version": "chan_bsp_event_v1",
        "event_id": "future-third-buy",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": "3B",
        "event_time": "2026-01-01 09:11:00",
        "as_of_root_l0_idx": 10,
        "as_of": {
            "root_l0_idx": 10,
            "verified": True,
            "snapshot_revision": "sha256:structure",
        },
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
        "center": {"content_fingerprint": fingerprint},
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
        },
    }

    current_prefix = _build(fixture, historical_events=[future])

    assert current_prefix["third_point_status"]["third_buy"][
        "project_state"
    ] == "ABSENT"
    assert current_prefix["chan_state"]["code"] == (
        "ABOVE_CENTER_WITHOUT_THIRD_BUY"
    )


def test_opposite_historical_third_point_does_not_override_current_side_case() -> None:
    fixture = _fixture(close=111.0)
    fingerprint = _build(fixture)["reference_center"]["content_fingerprint"]

    def event(code: str) -> dict:
        return {
            **_snapshot_binding(),
            "schema_version": "chan_bsp_event_v1",
            "event_id": f"event-{code}",
            "target_level": "L1",
            "bsp_family": "third",
            "bsp_code": code,
            "event_time": "2026-01-01 09:09:00",
            "analysis_state": "MORPHOLOGY_CONFIRMED",
            "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
            "center": {"content_fingerprint": fingerprint},
            "semantic_mapping": {
                "status": "engineering_only",
                "claims_original_text_equivalence": False,
            },
        }

    snapshot = _build(
        fixture,
        historical_events=[event("3B"), event("3S")],
    )

    assert snapshot["status"] == "ok"
    assert snapshot["chan_state"]["code"] == "ABOVE_CENTER_AFTER_THIRD_BUY"
    assert snapshot["third_point_status"]["third_sell"]["project_state"] == (
        "PROJECT_STRUCTURAL_CONFIRMED"
    )


@pytest.mark.parametrize(
    "mutation",
    [
        lambda event: event.pop("event_time"),
        lambda event: event.pop("as_of"),
        lambda event: event.update(symbol="EURUSD"),
        lambda event: event.update(base_level="5M"),
        lambda event: event["as_of"].update(verified=False),
        lambda event: event["as_of"].update(
            snapshot_revision="sha256:other"
        ),
        lambda event: event["revisions"].update(
            snapshot_revision="sha256:other"
        ),
    ],
)
def test_snapshot_rejects_third_event_without_exact_causal_binding(
    mutation,
) -> None:
    fixture = _fixture(close=111.0)
    fingerprint = _build(fixture)["reference_center"]["content_fingerprint"]
    event = {
        **_snapshot_binding(),
        "schema_version": "chan_bsp_event_v1",
        "event_id": "third-buy",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": "3B",
        "event_time": "2026-01-01 09:09:00",
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "structure_evidence": {"status": "MORPHOLOGY_CONFIRMED"},
        "center": {"content_fingerprint": fingerprint},
    }
    mutation(event)

    snapshot = _build(fixture, historical_events=[event])

    assert snapshot["third_point_status"]["third_buy"]["project_state"] == (
        "ABSENT"
    )
    assert snapshot["chan_state"]["code"] == (
        "ABOVE_CENTER_WITHOUT_THIRD_BUY"
    )


def test_snapshot_revision_ignores_exact_source_display_labels_only() -> None:
    from chan_bsp.market_structure_snapshot import build_blocked_structure_snapshot

    first = build_blocked_structure_snapshot(
        symbol="XAUUSD",
        base_level="1M",
        clock={"snapshot_revision": "sha256:structure-a"},
        reason="test",
        details={"source_final_unit_label": "old", "structure_revision": "sha256:a"},
    )
    second = build_blocked_structure_snapshot(
        symbol="XAUUSD",
        base_level="1M",
        clock={"snapshot_revision": "sha256:structure-a"},
        reason="test",
        details={"source_final_unit_label": "new", "structure_revision": "sha256:a"},
    )
    assert first["snapshot_revision"] == second["snapshot_revision"]
