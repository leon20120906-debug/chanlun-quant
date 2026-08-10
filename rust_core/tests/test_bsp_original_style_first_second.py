from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = Path(__file__).resolve().parent
for path in (SRC, TESTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_first_class_bsp_events import _downtrend_fixture, _run as run_first
from test_second_class_bsp_events import _production_l1_fixture


def _causal_trend_centers(side: str = "buy"):
    """Two confirmed child centers that qualify the production L1 leg as trend."""
    if side == "buy":
        ranges = ((96.0, 100.0), (90.0, 95.0))
    else:
        ranges = ((100.0, 104.0), (105.0, 110.0))
    return {
        "L0": {
            "centers": [
                {
                    "center_id": f"causal-{side}-{index}",
                    "parent_level": "L1",
                    "parent_segment_idx": 0,
                    "zd": zd,
                    "zg": zg,
                    "core_segment_indices": [0, 1, 2],
                    "segment_indices": [0, 1, 2],
                    "is_sure": True,
                    "parent_is_sure": True,
                    "terminal_child_is_sure": True,
                    "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
                }
                for index, (zd, zg) in enumerate(ranges, start=1)
            ]
        }
    }


def test_first_class_area_proxy_does_not_require_dif_dea_or_peak_shrink():
    levels, centers, metrics = _downtrend_fixture()
    metrics["L2"][7].update(
        {
            "dif_low": -8.0,
            "dea_low": -7.0,
            "macd_negative_peak_abs": 9.0,
        }
    )
    event = run_first(levels, centers, metrics)[0]
    assert event["bsp_code"] == "1B"
    assert event["evidence"]["macd_area_shrink"] is True
    assert event["evidence"]["strict_macd_divergence"] is True
    assert (
        event["evidence"]["strength_method"]
        == "completed_leg_directional_macd_area_proxy"
    )
    assert event["evidence"]["macd_is_auxiliary_evidence"] is True


def test_first_class_area_proxy_still_requires_completed_area_shrink():
    levels, centers, metrics = _downtrend_fixture()
    metrics["L2"][7]["negative_area"] = 10.0
    assert run_first(levels, centers, metrics) == []


def _causal_anchor(levels, *, as_of_root: int = 2):
    from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
    from chan_bsp.online.l0_trend_turn_anchor import (
        ANCHOR_KIND,
        ANCHOR_SCHEMA,
        EVIDENCE_SEMANTICS,
        SCHEMA_VERSION,
    )
    from chan_bsp.online.identity import stable_l0_trend_turn_anchor_id

    leg = levels["L1"]["segments"][0]
    fp = source_fingerprint(levels["L0"]["segments"][:3])
    event = {
        "schema_version": ANCHOR_SCHEMA,
        "event_id": "",
        "event_revision": "",
        "scope": {"symbol": "XAUUSD", "base_level": "1M"},
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": "causal_l0_trend_turn",
        "anchor_kind": ANCHOR_KIND,
        "anchor_schema": ANCHOR_SCHEMA,
        "claims_lower_level_first_class": False,
        "evidence_semantics": EVIDENCE_SEMANTICS,
        "side": "buy",
        "analysis_state": "NESTING_CONFIRMED",
        "state": "NESTING_CONFIRMED",
        "online_state": "ACTIVE",
        "formal_bsp": False,
        "is_backfilled": False,
        "structure_time": leg["t2"],
        "event_time": leg["t2"],
        "causal_leg": {
            "segment_idx": 0,
            "direction": "down",
            "root_l0_segment_indices": [0, 1, 2],
            "source_fingerprint": fp,
            "stable_slot": "slot:test",
        },
        "critical_leg": {
            "segment_idx": 0,
            "direction": "down",
            "root_l0_segment_indices": [0, 1, 2],
            "source_fingerprint": fp,
            "stable_slot": "slot:test",
        },
        "locator_leg": {
            "root_l0_segment_indices": [0, 1, 2],
            "source_fingerprint": fp,
        },
        "qualification": {
            "status": "QUALIFIED_PROXY",
            "proxy_type": "trend",
        },
        "as_of": {
            "root_l0_idx": as_of_root,
            "snapshot_mode": "prefix_recomputed",
            "snapshot_revision": "sha256:snap",
            "verified": True,
        },
        "locator_confirmation": {
            "status": "CONFIRMED",
            "is_current_snapshot_tail": True,
            "evidence_complete_at_root_l0_idx": as_of_root,
            "confirmed_at": leg["t2"],
        },
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        "semantic_mapping": {"claims_original_text_equivalence": False},
    }
    event["as_of_root_l0_idx"] = as_of_root
    event["event_id"] = stable_l0_trend_turn_anchor_id(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        side="buy",
        causal_leg_source_fingerprint=fp,
        locator_source_fingerprint=fp,
    )
    event["event_revision"] = bsp_event_revision(event)
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event["event_id"],
        "event_revision": event["event_revision"],
        "anchor_kind": ANCHOR_KIND,
        "anchor_schema": ANCHOR_SCHEMA,
        "is_backfilled": False,
        "state": "ACTIVE",
        "status": "ACTIVE",
        "causal_leg_source_fingerprint": fp,
        "event": event,
    }


def test_causal_l0_anchor_seeds_second_only_from_prior_ledger():
    from chan_bsp.online.l0_trend_turn_anchor import (
        append_realtime_l0_trend_turn_anchor,
    )
    from chan_bsp.second_class import detect_second_class_events

    levels, _ = _production_l1_fixture("buy")
    record = _causal_anchor(levels, as_of_root=2)
    # A current-prefix candidate is not passed to the detector on creation.
    common = dict(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=levels,
        centers_by_level=_causal_trend_centers(),
        first_class_events=[],
        as_of_root_l0_idx=8,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="test",
        level_revision="sha256:l1",
        snapshot_revision="sha256:snap",
    )
    assert detect_second_class_events(**common) == []
    ledger = append_realtime_l0_trend_turn_anchor(
        [],
        event=record["event"],
        clock={
            "as_of_root_l0_idx": 2,
            "as_of_bar_close_time": "2026-01-01 10:00:00",
            "generation_seq": 2,
        },
    )
    events = detect_second_class_events(
        **common,
        l0_trend_turn_anchor_ledger=ledger,
    )
    assert len(events) == 1
    assert events[0]["bsp_code"] == "2B"
    assert events[0]["structure_evidence"]["small_to_large"] is True
    assert events[0]["anchor_first_event"]["claims_lower_level_first_class"] is False


def test_causal_l0_anchor_rejects_backfill_and_revision_forgery():
    from chan_bsp.online.l0_trend_turn_anchor import (
        append_realtime_l0_trend_turn_anchor,
        validate_realtime_l0_trend_turn_anchor,
    )

    levels, _ = _production_l1_fixture("buy")
    record = _causal_anchor(levels)
    backfilled = dict(record)
    backfilled["is_backfilled"] = True
    assert validate_realtime_l0_trend_turn_anchor(backfilled)[0] is False
    forged = dict(record)
    forged["event_revision"] = "sha256:forged"
    assert validate_realtime_l0_trend_turn_anchor(forged)[0] is False
    backfilled_event = dict(backfilled["event"])
    backfilled_event["is_backfilled"] = True
    assert (
        append_realtime_l0_trend_turn_anchor(
            [],
            event=backfilled_event,
            clock={
                "as_of_root_l0_idx": 8,
                "generation_seq": 2,
                "as_of_bar_close_time": "2026-01-01 10:00:00",
            },
        )
        == []
    )


def test_causal_anchor_must_be_observed_at_real_root_and_only_seeds_later_prefix():
    from chan_bsp.online.l0_trend_turn_anchor import (
        append_realtime_l0_trend_turn_anchor,
        validate_realtime_l0_trend_turn_anchor,
    )
    from chan_bsp.second_class import detect_second_class_events

    levels, _ = _production_l1_fixture("buy")
    record = _causal_anchor(levels, as_of_root=2)
    ledger = append_realtime_l0_trend_turn_anchor(
        [],
        event=record["event"],
        clock={
            "as_of_root_l0_idx": 2,
            "as_of_bar_close_time": "2026-01-01 09:02:00",
            "generation_seq": 2,
        },
    )
    assert len(ledger) == 1
    assert validate_realtime_l0_trend_turn_anchor(
        ledger[0], current_cutoff=8
    )[0] is True
    common = dict(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=levels,
        centers_by_level=_causal_trend_centers(),
        first_class_events=[],
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="test",
        level_revision="sha256:l1",
        snapshot_revision="sha256:snap",
    )
    assert detect_second_class_events(
        **common,
        as_of_root_l0_idx=2,
        l0_trend_turn_anchor_ledger=ledger,
    ) == []
    events = detect_second_class_events(
        **common,
        as_of_root_l0_idx=8,
        l0_trend_turn_anchor_ledger=ledger,
    )
    assert [event["bsp_code"] for event in events] == ["2B"]


def test_causal_anchor_rejects_future_as_of_with_short_roots_and_same_prefix_feed():
    from chan_bsp.events import bsp_event_revision
    from chan_bsp.online.l0_trend_turn_anchor import (
        append_realtime_l0_trend_turn_anchor,
        validate_realtime_l0_trend_turn_anchor,
    )

    levels, _ = _production_l1_fixture("buy")
    forged = _causal_anchor(levels, as_of_root=8)
    # Roots 0..2 are not evidence for cutoff 8, even when all revisions and
    # locator fields are recomputed consistently.
    assert validate_realtime_l0_trend_turn_anchor(forged)[0] is False
    assert append_realtime_l0_trend_turn_anchor(
        [],
        event=forged["event"],
        clock={
            "as_of_root_l0_idx": 8,
            "as_of_bar_close_time": "2026-01-01 09:08:00",
            "generation_seq": 8,
        },
    ) == []


def test_direct_second_detector_rejects_equal_cutoff_for_both_ledger_aliases():
    """A causal anchor is consumable only by a strictly later prefix."""
    from chan_bsp.online.l0_trend_turn_anchor import append_realtime_l0_trend_turn_anchor
    from chan_bsp.second_class import detect_second_class_events

    levels, _ = _production_l1_fixture("buy")
    record = _causal_anchor(levels, as_of_root=2)
    ledger = append_realtime_l0_trend_turn_anchor(
        [],
        event=record["event"],
        clock={
            "as_of_root_l0_idx": 2,
            "as_of_bar_close_time": "2026-01-01 09:02:00",
            "generation_seq": 2,
        },
    )
    common = dict(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=levels,
        centers_by_level=_causal_trend_centers(),
        first_class_events=[],
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="test",
        level_revision="sha256:l1",
        snapshot_revision="sha256:snap",
        as_of_root_l0_idx=2,
    )
    for key in ("l0_trend_turn_anchor_ledger", "l0_trend_turn_anchors"):
        assert detect_second_class_events(**common, **{key: ledger}) == []


def test_causal_priority_ignores_historical_first_shape_without_realtime_ledger():
    from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision
    from chan_bsp.online.l0_trend_turn_anchor import ANCHOR_KIND
    from chan_bsp.online.l0_trend_turn_anchor import append_realtime_l0_trend_turn_anchor
    from chan_bsp.second_class import detect_second_class_events

    levels, _ = _production_l1_fixture("buy")
    causal_record = _causal_anchor(levels, as_of_root=2)
    historical = deepcopy(causal_record["event"])
    historical.update(
        {
            "event_id": "historical-final-first-shape",
            "bsp_family": "first",
            "bsp_type": "first_buy",
            "bsp_code": "1B",
            "anchor_kind": "",
            "anchor_schema": "",
            "claims_lower_level_first_class": None,
            "evidence_semantics": "",
            "analysis_state": "NESTING_CONFIRMED",
            "state": "NESTING_CONFIRMED",
            "readiness": {"status": "NESTING_CONFIRMED"},
            "locator_confirmation": {
                "status": "CONFIRMED",
                "is_current_snapshot_tail": True,
            },
            "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        }
    )
    historical.pop("online_state", None)
    historical["event_revision"] = bsp_event_revision(historical)
    ledger = append_realtime_l0_trend_turn_anchor(
        [],
        event=causal_record["event"],
        clock={
            "as_of_root_l0_idx": 2,
            "as_of_bar_close_time": "2026-01-01 09:02:00",
            "generation_seq": 2,
        },
    )
    realtime_first_record = {
        "schema_version": "realtime_first_class_anchor_v1",
        "event_id": historical["event_id"],
        "event_revision": historical["event_revision"],
        "signal_id": "signal-historical-but-observed",
        "signal_time": "2026-01-01 09:02:00",
        "decision_cutoff_time": "2026-01-01 09:02:00",
        "is_backfilled": False,
        "state": "ACTIVE",
        "status": "ACTIVE",
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        "scope": {"symbol": "XAUUSD", "base_level": "1M"},
        "event": historical,
    }
    kwargs = dict(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=levels,
        centers_by_level=_causal_trend_centers(),
        first_class_events=[historical],
        realtime_first_class_events=[],
        as_of_root_l0_idx=8,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="test",
        level_revision="sha256:l1",
        snapshot_revision="sha256:snap",
        l0_trend_turn_anchor_ledger=ledger,
    )
    events = detect_second_class_events(**kwargs)
    assert any(
        event["anchor_first_event"].get("anchor_kind") == ANCHOR_KIND
        for event in events
    )
    events_with_valid_realtime_first = detect_second_class_events(
        **{**kwargs, "realtime_first_class_events": [realtime_first_record]}
    )
    assert all(
        event["anchor_first_event"].get("anchor_kind") != ANCHOR_KIND
        for event in events_with_valid_realtime_first
    )


def test_l0_anchor_window_renumbering_is_idempotent_but_content_revision_supersedes():
    from chan_bsp.events import bsp_event_revision
    from chan_bsp.online.identity import stable_l0_trend_turn_anchor_id
    from chan_bsp.online.l0_trend_turn_anchor import append_realtime_l0_trend_turn_anchor

    levels, _ = _production_l1_fixture("buy")
    record = _causal_anchor(levels, as_of_root=2)
    clock = {
        "as_of_root_l0_idx": 2,
        "as_of_bar_close_time": "2026-01-01 09:02:00",
        "generation_seq": 2,
    }
    ledger = append_realtime_l0_trend_turn_anchor([], event=record["event"], clock=clock)
    shifted = deepcopy(record["event"])
    shifted["causal_leg"]["segment_idx"] = 99
    shifted["critical_leg"]["segment_idx"] = 99
    shifted["event_revision"] = bsp_event_revision(shifted)
    shifted_ledger = append_realtime_l0_trend_turn_anchor(
        ledger, event=shifted, clock={**clock, "generation_seq": 3}
    )
    assert len(shifted_ledger) == 1
    assert shifted_ledger[0]["state"] == "ACTIVE"
    assert shifted_ledger[0]["event_revision"] == record["event"]["event_revision"]

    revised = deepcopy(record["event"])
    revised_fp = "sha256:causal-leg-revised"
    revised["causal_leg"]["source_fingerprint"] = revised_fp
    revised["critical_leg"]["source_fingerprint"] = revised_fp
    revised["locator_leg"]["source_fingerprint"] = revised_fp
    revised["event_id"] = stable_l0_trend_turn_anchor_id(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        side="buy",
        causal_leg_source_fingerprint=revised_fp,
        locator_source_fingerprint=revised_fp,
    )
    revised["event_revision"] = bsp_event_revision(revised)
    superseded = append_realtime_l0_trend_turn_anchor(
        shifted_ledger, event=revised, clock={**clock, "generation_seq": 4}
    )
    assert len(superseded) == 2
    assert superseded[0]["state"] == "SUPERSEDED"
    assert superseded[1]["state"] == "ACTIVE"


def test_causal_anchor_loses_formal_status_when_current_centers_are_missing():
    from chan_bsp.online.l0_trend_turn_anchor import append_realtime_l0_trend_turn_anchor
    from chan_bsp.second_class import detect_second_class_events

    levels, _ = _production_l1_fixture("buy")
    record = _causal_anchor(levels, as_of_root=2)
    ledger = append_realtime_l0_trend_turn_anchor(
        [],
        event=record["event"],
        clock={
            "as_of_root_l0_idx": 2,
            "as_of_bar_close_time": "2026-01-01 09:02:00",
            "generation_seq": 2,
        },
    )
    events = detect_second_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=levels,
        centers_by_level={},
        first_class_events=[],
        as_of_root_l0_idx=8,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="test",
        level_revision="sha256:l1",
        snapshot_revision="sha256:snap",
        l0_trend_turn_anchor_ledger=ledger,
    )
    assert events == []
