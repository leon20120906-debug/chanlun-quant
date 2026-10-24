from __future__ import annotations

import sys
import hashlib
import json
from copy import deepcopy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DELIVERY_SRC = ROOT.parents[1] / "delivery" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _l0(idx: int, p1: float, p2: float, direction: str) -> dict:
    return {
        "idx": idx,
        "direction": direction,
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "t1": f"2026-01-01 09:0{idx - 1}:00",
        "t2": f"2026-01-01 09:0{idx}:00",
        "source_level": "L0_input",
        "is_sure": True,
        "source_level_local_indices": [idx],
        "source_root_l0_segment_indices": [idx],
    }


def _bundle(*, crossed: bool = False, extended: bool = False) -> dict:
    l0 = [
        _l0(1, 100, 108, "up"),
        _l0(2, 108, 104, "down"),
        _l0(3, 104, 112, "up"),
        _l0(4, 112, 110, "down"),
        _l0(5, 110, 111, "up"),
        _l0(6, 111, 107 if crossed else 109, "down"),
    ]
    if extended:
        l0.append(_l0(7, 109, 109.5, "up"))
    l1 = [
        {
            "idx": 9,
            "direction": "down",
            "p1": 110,
            "p2": 100,
            "t1": "2026-01-01 08:59:00",
            "t2": l0[0]["t1"],
            "is_sure": True,
            "source_root_l0_segment_indices": [0],
        },
        {
            "idx": 10,
            "direction": "up",
            "p1": 100,
            "p2": 108,
            "t1": l0[0]["t1"],
            "t2": l0[0]["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [1],
        },
        {
            "idx": 11,
            "direction": "down",
            "p1": 108,
            "p2": 104,
            "t1": l0[1]["t1"],
            "t2": l0[1]["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [2],
        },
        {
            "idx": 12,
            "direction": "up",
            "p1": 104,
            "p2": 112,
            "t1": l0[2]["t1"],
            "t2": l0[2]["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [3],
        },
    ]
    pending_indices = list(range(4, 8 if extended else 7))
    l0.insert(0, {
        **_l0(0, 110, 100, 'down'),
        't1': '2026-01-01 08:59:00', 't2': '2026-01-01 09:00:00',
    })
    return {
        "levels": {
            "L0": {"segments": l0},
            "L1": {"segments": l1},
            "L2": {
                "segments": [
                    {
                        "idx": 1,
                        "direction": "up",
                        "p1": 110,
                        "p2": 112,
                        "t1": l0[0]["t1"],
                        "t2": l0[3]["t2"],
                        "is_sure": True,
                        "source_root_l0_segment_indices": [0, 1, 2, 3],
                    }
                ]
            },
        },
        "centers_by_level": {
            "L1": [
                {
                    "center_id": 99,
                    "start_seg_idx": 9,
                    "end_seg_idx": 11,
                    "segment_indices": [9, 10, 11],
                    "core_segment_indices": [9, 10, 11],
                    "leave_seg_idx": 12,
                    "zd": 104,
                    "zg": 108,
                    "lifecycle_state": "LEFT_INSIDE_PARENT",
                    "parent_level": "L2",
                    "parent_segment_idx": 1,
                    "parent_is_sure": True,
                }
            ]
        },
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "final_boundary_pending_units": [
                            {
                                "unit_type": "boundary_pending",
                                "boundary_pending_side": "suffix",
                                "segment_indices": pending_indices,
                                "direction": "down",
                            }
                        ]
                    },
                }
            ]
        },
    }


def _third_tail_metrics(
    bundle: dict, *, divergent: bool = True, side: str = "buy"
) -> dict:
    l0 = bundle["levels"]["L0"]["segments"]
    by_idx = {row['idx']: row for row in l0}
    previous, terminal = by_idx[4], by_idx[6]
    values = (
        {
            4: {
                "negative_area": 10,
                "macd_negative_peak_abs": 4,
                "dif_low": -5,
                "dea_low": -4,
                "bar_count": 8,
            },
            6: {
                "negative_area": 4 if divergent else 12,
                "macd_negative_peak_abs": 2,
                "dif_low": -2,
                "dea_low": -1,
                "bar_count": 7,
            },
        }
        if side == "buy"
        else {
            4: {
                "positive_area": 10,
                "macd_positive_peak": 4,
                "dif_high": 5,
                "dea_high": 4,
                "bar_count": 8,
            },
            6: {
                "positive_area": 4 if divergent else 12,
                "macd_positive_peak": 2,
                "dif_high": 2,
                "dea_high": 1,
                "bar_count": 7,
            },
        }
    )
    for idx, row in ((4, previous), (6, terminal)):
        values[idx].update(
            {
                "segment_idx": idx,
                "segment_t1": row["t1"],
                "segment_t2": row["t2"],
                "source_root_l0_segment_indices": [idx],
                "macd_revision": "sha256:macd-l0",
            }
        )
    return values


def _active_tail_metrics(
    bundle: dict,
    *,
    previous_idx: int,
    terminal_idx: int,
    side: str,
) -> dict:
    l0_by_idx = {
        int(row["idx"]): row for row in bundle["levels"]["L0"]["segments"]
    }
    previous = l0_by_idx[previous_idx]
    terminal = l0_by_idx[terminal_idx]
    values = (
        {
            previous_idx: {
                "negative_area": 10,
                "macd_negative_peak_abs": 4,
                "dif_low": -5,
                "dea_low": -4,
                "bar_count": 8,
            },
            terminal_idx: {
                "negative_area": 4,
                "macd_negative_peak_abs": 2,
                "dif_low": -2,
                "dea_low": -1,
                "bar_count": 7,
            },
        }
        if side == "buy"
        else {
            previous_idx: {
                "positive_area": 10,
                "macd_positive_peak": 4,
                "dif_high": 5,
                "dea_high": 4,
                "bar_count": 8,
            },
            terminal_idx: {
                "positive_area": 4,
                "macd_positive_peak": 2,
                "dif_high": 2,
                "dea_high": 1,
                "bar_count": 7,
            },
        }
    )
    for idx, row in ((previous_idx, previous), (terminal_idx, terminal)):
        values[idx].update(
            {
                "segment_idx": idx,
                "segment_t1": row["t1"],
                "segment_t2": row["t2"],
                "source_root_l0_segment_indices": list(
                    row["source_root_l0_segment_indices"]
                ),
                "macd_revision": "sha256:active-tail-l0",
            }
        )
    return values


def _mirror_third_bundle(bundle: dict) -> dict:
    mirrored = deepcopy(bundle)
    for level in ("L0", "L1", "L2"):
        for row in mirrored["levels"].get(level, {}).get("segments", []):
            for key in ("p1", "p2", "low", "high"):
                if row.get(key) is not None:
                    row[key] = 210 - float(row[key])
            if row.get("low") is not None and row.get("high") is not None:
                row["low"], row["high"] = row["high"], row["low"]
            direction = str(row.get("direction") or "").lower()
            row["direction"] = "down" if direction == "up" else "up"
    center = mirrored["centers_by_level"]["L1"][0]
    center["zd"], center["zg"] = 210 - center["zg"], 210 - center["zd"]
    pending = mirrored["analysis_report"]["levels"][0]["payload"][
        "final_boundary_pending_units"
    ][0]
    pending["direction"] = "up"
    return mirrored


def _second_bundle() -> tuple[dict, dict]:
    from chan_bsp.events import source_fingerprint

    l0 = [
        _l0(1, 110, 100, "down"),
        _l0(2, 100, 115, "up"),
        _l0(3, 115, 110, "down"),
        _l0(4, 110, 112, "up"),
        _l0(5, 112, 105, "down"),
    ]
    l1 = [
        {
            "idx": 10,
            "direction": "down",
            "p1": 110,
            "p2": 100,
            "t1": l0[0]["t1"],
            "t2": l0[0]["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [1],
        },
        {
            "idx": 11,
            "direction": "up",
            "p1": 100,
            "p2": 115,
            "t1": l0[1]["t1"],
            "t2": l0[1]["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [2],
        },
    ]
    bundle = {
        "levels": {"L0": {"segments": l0}, "L1": {"segments": l1}},
        "centers_by_level": {"L1": []},
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "final_boundary_pending_units": [
                            {
                                "unit_type": "boundary_pending",
                                "boundary_pending_side": "suffix",
                                "segment_indices": [3, 4, 5],
                                "direction": "down",
                            }
                        ]
                    },
                }
            ]
        },
    }
    anchor = {
        "event_id": "first-buy-realtime",
        "event_revision": "sha256:first",
        "bsp_family": "first",
        "bsp_code": "1B",
        "side": "buy",
        "target_level": "L1",
        "critical_leg": {
            "source_fingerprint": source_fingerprint([l0[0]]),
            "root_l0_segment_indices": [1],
        },
    }
    return bundle, anchor


def _realtime_first_anchor_envelope(anchor: dict, bundle: dict) -> dict:
    """Build the persisted envelope consumed by the strict observer gate."""
    from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision

    event = deepcopy(anchor)
    event.update(
        {
            "schema_version": "chan_bsp_event_v1",
            "scope": {"symbol": "XAUUSD", "base_level": "1M"},
            "symbol": "XAUUSD",
            "base_level": "1M",
            "analysis_state": "NESTING_CONFIRMED",
            "state": "NESTING_CONFIRMED",
            "is_backfilled": False,
            "as_of": {
                "root_l0_idx": 1,
                "snapshot_mode": "prefix_recomputed",
                "verified": True,
            },
            "as_of_root_l0_idx": 1,
            "locator_confirmation": {
                "status": "CONFIRMED",
                "is_current_snapshot_tail": True,
            },
            "readiness": {"status": "NESTING_CONFIRMED"},
            "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        }
    )
    event["event_revision"] = bsp_event_revision(event)
    return {
        "schema_version": "realtime_first_class_anchor_v1",
        "event_id": event["event_id"],
        "event_revision": event["event_revision"],
        "signal_id": f"signal-{event['event_id']}",
        "signal_time": "2026-01-01 09:01:00",
        "decision_cutoff_time": "2026-01-01 09:01:00",
        "is_backfilled": False,
        "state": "ACTIVE",
        "status": "ACTIVE",
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        "scope": {"symbol": "XAUUSD", "base_level": "1M"},
        "event": event,
    }


def _mirror_buy_sell_bundle(bundle: dict, *, pivot: float = 220.0) -> dict:
    mirrored = deepcopy(bundle)
    levels = mirrored.get("levels") or {}
    for level_payload in levels.values():
        for row in (level_payload or {}).get("segments") or []:
            old_p1 = float(row["p1"])
            old_p2 = float(row["p2"])
            old_low = float(row.get("low", min(old_p1, old_p2)))
            old_high = float(row.get("high", max(old_p1, old_p2)))
            row["p1"] = pivot - old_p1
            row["p2"] = pivot - old_p2
            row["low"] = pivot - old_high
            row["high"] = pivot - old_low
            row["direction"] = (
                "down" if row.get("direction") == "up" else "up"
            )
    for level_payload in (mirrored.get("centers_by_level") or {}).values():
        centers = (
            (level_payload or {}).get("centers") or []
            if isinstance(level_payload, dict)
            else level_payload or []
        )
        for center in centers:
            old_zd = float(center["zd"])
            old_zg = float(center["zg"])
            center["zd"] = pivot - old_zg
            center["zg"] = pivot - old_zd
            if center.get("parent_direction") in {"up", "down"}:
                center["parent_direction"] = (
                    "down"
                    if center["parent_direction"] == "up"
                    else "up"
                )
    for report_level in (mirrored.get("analysis_report") or {}).get("levels") or []:
        payload = report_level.get("payload") or {}
        for unit in payload.get("final_boundary_pending_units") or []:
            if unit.get("direction") in {"up", "down"}:
                unit["direction"] = (
                    "down" if unit["direction"] == "up" else "up"
                )
    return mirrored


def _first_bundle() -> dict:
    l0 = [
        _l0(1, 100, 110, "up"),
        _l0(2, 110, 105, "down"),
        _l0(3, 105, 112, "up"),
        _l0(4, 112, 108, "down"),
        _l0(5, 108, 118, "up"),
        _l0(6, 118, 113, "down"),
        _l0(7, 113, 117, "up"),
        _l0(8, 117, 115, "down"),
        _l0(9, 115, 120, "up"),
    ]
    l1 = [
        {
            "idx": 10 + pos,
            "direction": row["direction"],
            "p1": row["p1"],
            "p2": row["p2"],
            "t1": row["t1"],
            "t2": row["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [pos + 1],
        }
        for pos, row in enumerate(l0[:6])
    ]
    return {
        "levels": {
            "L0": {"segments": l0},
            "L1": {"segments": l1},
            "L2": {
                "segments": [
                    {
                        "idx": 1,
                        "direction": "up",
                        "p1": 100,
                        "p2": 113,
                        "t1": l0[0]["t1"],
                        "t2": l0[5]["t2"],
                        "is_sure": True,
                        "source_root_l0_segment_indices": [1, 2, 3, 4, 5, 6],
                    }
                ]
            },
        },
        "centers_by_level": {
            "L1": [
                {
                    "center_id": 1,
                    "start_seg_idx": 10,
                    "core_start_seg_idx": 10,
                    "end_seg_idx": 12,
                    "segment_indices": [10, 11, 12],
                    "core_segment_indices": [10, 11, 12],
                    "zd": 105,
                    "zg": 110,
                    "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
                    "parent_level": "L2",
                    "parent_segment_idx": 1,
                    "parent_direction": "up",
                },
                {
                    "center_id": 2,
                    "start_seg_idx": 13,
                    "core_start_seg_idx": 13,
                    "end_seg_idx": 15,
                    "segment_indices": [13, 14, 15],
                    "core_segment_indices": [13, 14, 15],
                    "zd": 113,
                    "zg": 116,
                    "lifecycle_state": "LIVE_TAIL_OPEN",
                    "parent_level": "L2",
                    "parent_segment_idx": 1,
                    "parent_direction": "up",
                },
            ]
        },
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "final_boundary_pending_units": [
                            {
                                "unit_type": "boundary_pending",
                                "boundary_pending_side": "suffix",
                                "segment_indices": [7, 8, 9],
                                "direction": "up",
                            }
                        ]
                    },
                }
            ]
        },
    }


def _first_pending_parent_bundle() -> dict:
    """Mirror the production boundary-pending center shape.

    ``same_level_delivery._rescan_centers_within_official_boundary_pending_parent``
    assigns the next (not-yet-final) L2 index to every center inside the suffix,
    marks every one LIVE_TAIL_OPEN, and freezes the provisional parent by a
    content fingerprint.  There is intentionally no matching row in
    ``levels[L2]`` yet.
    """
    bundle = _first_bundle()
    child_indices = list(range(10, 16))
    root_indices = list(range(1, 7))
    identity = {
        "source_level": "L1",
        "parent_level": "L2",
        "child_indices": child_indices,
        "root_l0_indices": root_indices,
        "direction": "up",
        "boundary_pending_side": "suffix",
    }
    canonical = json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    fingerprint = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    for center in bundle["centers_by_level"]["L1"]:
        center.update(
            {
                "parent_segment_idx": 2,
                "parent_direction": "up",
                "source_level": "L1",
                "scope_rule": (
                    "rescan_from_scratch_inside_one_official_"
                    "boundary_pending_parent"
                ),
                "lifecycle_state": "LIVE_TAIL_OPEN",
                "is_live_tail": True,
                "eligible_for_leave_based_bsp": False,
                "is_sure": False,
                "parent_is_sure": False,
                "parent_pending": True,
                "parent_pending_unit_id": "L2.pending.suffix",
                "parent_pending_side": "suffix",
                "parent_source_level_local_indices": child_indices,
                "parent_source_root_l0_segment_indices": root_indices,
                "parent_scope_fingerprint": fingerprint,
            }
        )
    return bundle


def _first_pending_parent_bundle_from_delivery_builder() -> dict:
    """Build two pending-parent centers with the production rescan function."""
    if str(DELIVERY_SRC) not in sys.path:
        sys.path.insert(0, str(DELIVERY_SRC))
    from chan_recursive_engine.pipeline.same_level_delivery import (
        _rescan_centers_within_official_boundary_pending_parent,
    )

    points = [
        (100, 110, "up"),
        (110, 105, "down"),
        (105, 109, "up"),
        (109, 106, "down"),
        (106, 120, "up"),
        (120, 115, "down"),
        (115, 119, "up"),
        (119, 116, "down"),
        (116, 123, "up"),
        (123, 120, "down"),
        (120, 125, "up"),
    ]
    l0 = []
    for idx, (p1, p2, direction) in enumerate(points, start=1):
        row = _l0(idx, p1, p2, direction)
        row["t1"] = f"2026-01-01 09:{idx - 1:02d}:00"
        row["t2"] = f"2026-01-01 09:{idx:02d}:00"
        l0.append(row)
    l1 = [
        {
            **dict(row),
            "source_level": "L1",
        }
        for row in l0[:8]
    ]
    centers = _rescan_centers_within_official_boundary_pending_parent(
        source_level="L1",
        parent_level="L2",
        source_segments=l1,
        final_parent_segments=[],
        level_payload={
            "final_units": [
                {
                    "unit_type": "boundary_pending",
                    "boundary_pending_side": "suffix",
                    "segment_indices": list(range(1, 9)),
                    "direction": "up",
                    "final_unit_id": "L2.pending.suffix",
                }
            ]
        },
        center_id_offset=0,
    )
    assert len(centers) == 2
    return {
        "levels": {
            "L0": {"segments": l0},
            "L1": {"segments": l1},
            "L2": {"segments": []},
        },
        "centers_by_level": {"L1": centers},
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "final_boundary_pending_units": [
                            {
                                "unit_type": "boundary_pending",
                                "boundary_pending_side": "suffix",
                                "segment_indices": [9, 10, 11],
                                "direction": "up",
                            }
                        ]
                    },
                }
            ]
        },
    }


def test_active_tail_projection_is_read_only_stable_and_cutoff_bound() -> None:
    from chan_bsp.online.tail_projection import project_active_l1_tail

    bundle = _bundle()
    before = deepcopy(bundle)
    first = project_active_l1_tail(bundle=bundle, as_of_root_l0_idx=6)
    assert first is not None
    assert first["projection_layer"] == "prospective_tail"
    assert first["root_l0_segment_indices"] == [4, 5, 6]
    assert first["direction"] == "down"
    assert first["low"] == 109
    assert first["chan_movement_qualified"] is False
    assert first["official_structure_mutated"] is False
    assert bundle == before

    second = project_active_l1_tail(bundle=_bundle(extended=True), as_of_root_l0_idx=7)
    assert second is not None
    assert second["tail_id"] == first["tail_id"]
    assert second["tail_revision"] != first["tail_revision"]

    assert project_active_l1_tail(bundle=bundle, as_of_root_l0_idx=5) is None


def test_third_buy_enters_watch_before_the_return_is_an_official_l1_segment() -> None:
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    events = observe_prospective_third_class_setups(
        bundle=_bundle(),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
    )
    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "3B"
    assert event["is_prospective"] is True
    assert event["readiness"]["status"] == "PROSPECTIVE_TAIL_WATCH"
    assert event["trigger"]["status"] == "BLOCKED"
    assert event["delivery"]["status"] == "BLOCKED"
    assert event["critical_leg"]["segment_idx"] is None
    assert event["center"]["lifecycle_state_at_first_observation"] == (
        "LEFT_INSIDE_PARENT"
    )

    crossed = observe_prospective_third_class_setups(
        bundle=_bundle(crossed=True),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot-crossed",
    )
    assert crossed == []


def test_third_buy_watches_confirmed_return_inside_live_pending_parent() -> None:
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    bundle = _bundle()
    bundle["levels"]["L1"]["segments"].append(
        {
            "idx": 13,
            "direction": "down",
            "p1": 112,
            "p2": 109,
            "low": 109,
            "high": 112,
            "t1": bundle["levels"]["L0"]["segments"][4]["t1"],
            "t2": bundle["levels"]["L0"]["segments"][6]["t2"],
            "is_sure": True,
            "source_root_l0_segment_indices": [4, 5, 6],
        }
    )
    bundle["levels"]["L2"]["segments"] = []
    center = bundle["centers_by_level"]["L1"][0]
    center.update(
        {
            "leave_seg_idx": 12,
            "lifecycle_state": "LIVE_TAIL_OPEN",
            "parent_segment_idx": 1,
            "parent_pending": True,
            "parent_is_sure": False,
            "eligible_for_leave_based_bsp": False,
            "parent_source_root_l0_segment_indices": [0, 1, 2, 3, 4, 5, 6],
        }
    )

    events = observe_prospective_third_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:live-pending-parent",
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "3B"
    assert event["formal_bsp"] is False
    assert event["projection_layer"] == "live_center_confirmed_first_return"
    assert event["critical_leg"]["segment_idx"] == 13
    assert event["critical_leg"]["root_l0_segment_indices"] == [4, 5, 6]
    assert event["readiness"]["status"] == "PROSPECTIVE_TAIL_WATCH"
    assert event["trigger"]["status"] == "BLOCKED"
    assert event["center"]["lifecycle_state_at_first_observation"] == (
        "LIVE_TAIL_OPEN"
    )


def test_third_buy_exposes_current_l0_positioning_without_formal_trigger() -> None:
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    bundle = _bundle()
    events = observe_prospective_third_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
        l0_macd_metrics_by_idx=_third_tail_metrics(bundle),
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "3B"
    assert event["analysis_state"] == "PROSPECTIVE_TAIL_RESEARCH"
    assert event["readiness"]["status"] == "PROVISIONAL_L0_READY"
    assert event["locator_confirmation"]["status"] == "CONFIRMED"
    assert event["locator_confirmation"]["is_current_snapshot_tail"] is True
    assert event["locator_confirmation"]["terminal_leg_state"] == "CONFIRMED"
    assert event["actionability"]["status"] == "RESEARCH_ONLY"
    assert event["trigger"]["status"] == "BLOCKED"
    assert event["delivery"]["status"] == "BLOCKED"
    assert event["formal_third_class_qualified"] is False
    assert event["formal_bsp"] is False
    assert event["semantic_mapping"]["status"] == "engineering_only"


def test_third_buy_waits_when_current_l0_positioning_has_no_strict_divergence() -> None:
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    bundle = _bundle()
    events = observe_prospective_third_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
        l0_macd_metrics_by_idx=_third_tail_metrics(bundle, divergent=False),
    )

    assert len(events) == 1
    event = events[0]
    assert event["analysis_state"] == "PROSPECTIVE_TAIL_RESEARCH"
    assert event["readiness"]["status"] == "WAIT_L0_POSITIONING"
    assert event["locator_confirmation"]["status"] == "PENDING"
    assert event["locator_confirmation"]["reason"] == "strict_l0_divergence_missing"
    assert event["trigger"]["status"] == "BLOCKED"


def test_third_l0_positioning_does_not_treat_missing_is_sure_as_confirmed() -> None:
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    bundle = _bundle()
    next(row for row in bundle["levels"]["L0"]["segments"] if row['idx'] == 4).pop("is_sure")
    event = observe_prospective_third_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
        l0_macd_metrics_by_idx=_third_tail_metrics(bundle),
    )[0]

    assert event["readiness"]["status"] == "WAIT_L0_POSITIONING"
    assert event["locator_confirmation"]["status"] == "PENDING"
    assert event["locator_confirmation"]["reason"] == (
        "terminal_l0_direction_or_confirmation_mismatch"
    )


def test_third_sell_exposes_mirrored_current_l0_positioning() -> None:
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    bundle = _mirror_third_bundle(_bundle())
    events = observe_prospective_third_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
        l0_macd_metrics_by_idx=_third_tail_metrics(bundle, side="sell"),
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "3S"
    assert event["side"] == "sell"
    assert event["readiness"]["status"] == "PROVISIONAL_L0_READY"
    assert event["locator_confirmation"]["status"] == "CONFIRMED"
    assert event["formal_bsp"] is False
    assert event["trigger"]["status"] == "BLOCKED"


def test_prospective_and_later_formal_third_event_share_one_hypothesis() -> None:
    from chan_bsp.online.identity import stable_hypothesis_id
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    prospective = observe_prospective_third_class_setups(
        bundle=_bundle(),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
    )[0]
    formal = deepcopy(prospective)
    formal.update(
        {
            "schema_version": "chan_bsp_event_v1",
            "event_id": "bsp-formal-third-buy",
            "is_prospective": False,
        }
    )
    assert stable_hypothesis_id(
        prospective,
        rules_revision="rules",
    ) == stable_hypothesis_id(formal, rules_revision="rules")


def test_third_hypothesis_freezes_departure_and_return_start_not_tail_endpoint() -> None:
    from chan_bsp.online.identity import stable_hypothesis_id
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    event = observe_prospective_third_class_setups(
        bundle=_bundle(),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:snapshot",
    )[0]
    extended = deepcopy(event)
    extended["prospective_tail"]["t2"] = "2026-01-01 09:07:00"
    extended["prospective_tail"]["root_l0_segment_indices"].append(7)
    extended["critical_leg"]["root_l0_segment_indices"].append(7)

    changed_departure = deepcopy(event)
    changed_departure["leave_leg"]["source_fingerprint"] = "sha256:other"

    original_id = stable_hypothesis_id(event, rules_revision="rules")
    assert stable_hypothesis_id(extended, rules_revision="rules") == original_id
    assert (
        stable_hypothesis_id(changed_departure, rules_revision="rules")
        != original_id
    )


def test_third_hypothesis_does_not_drift_when_live_parent_tail_extends() -> None:
    from chan_bsp.online.identity import stable_hypothesis_id
    from chan_bsp.online.third_class_observer import (
        observe_prospective_third_class_setups,
    )

    first_bundle = _bundle()
    first_bundle["levels"]["L2"]["segments"][0]["is_sure"] = False
    first = observe_prospective_third_class_setups(
        bundle=first_bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:first",
    )[0]

    extended_bundle = _bundle()
    parent = extended_bundle["levels"]["L2"]["segments"][0]
    parent["is_sure"] = False
    parent["source_root_l0_segment_indices"] = [0, 1, 2, 3, 4]
    parent["t2"] = extended_bundle["levels"]["L0"]["segments"][4]["t2"]
    parent["p2"] = extended_bundle["levels"]["L0"]["segments"][4]["p2"]
    extended = observe_prospective_third_class_setups(
        bundle=extended_bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=6,
        snapshot_revision="sha256:extended",
    )[0]

    assert first["center"]["parent_fingerprint"] != (
        extended["center"]["parent_fingerprint"]
    )
    assert stable_hypothesis_id(
        first,
        rules_revision="rules",
    ) == stable_hypothesis_id(extended, rules_revision="rules")


def test_second_buy_watch_uses_only_realtime_first_anchor_and_first_return_tail() -> None:
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    bundle, anchor = _second_bundle()
    anchor_envelope = _realtime_first_anchor_envelope(anchor, bundle)
    assert (
        observe_prospective_second_class_setups(
            bundle=bundle,
            first_class_events=[],
            symbol="XAUUSD",
            base_level="1M",
            as_of_root_l0_idx=5,
            snapshot_revision="sha256:no-anchor",
        )
        == []
    )
    events = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[anchor_envelope],
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=5,
        snapshot_revision="sha256:with-anchor",
    )
    assert len(events) == 1
    assert events[0]["bsp_code"] == "2B"
    assert events[0]["structural_candidate"]["first_return_ordinal"] == 1
    assert events[0]["trigger"]["status"] == "BLOCKED"


def test_second_buy_watch_rejects_naked_historical_first_event():
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    bundle, anchor = _second_bundle()
    assert observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[anchor],
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=5,
        snapshot_revision="sha256:naked-first",
    ) == []


def test_second_buy_exposes_active_l0_divergence_without_formal_trigger() -> None:
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    bundle, anchor = _second_bundle()
    bundle["levels"]["L0"]["segments"][-1]["is_sure"] = False
    anchor_envelope = _realtime_first_anchor_envelope(anchor, bundle)
    events = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[anchor_envelope],
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=5,
        snapshot_revision="sha256:second-active-l0",
        l0_macd_metrics_by_idx=_active_tail_metrics(
            bundle,
            previous_idx=3,
            terminal_idx=5,
            side="buy",
        ),
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "2B"
    assert event["formal_bsp"] is False
    assert event["readiness"]["status"] == "PROVISIONAL_L0_READY"
    assert event["locator_confirmation"]["status"] == "CONFIRMED"
    assert event["locator_confirmation"]["terminal_leg_state"] == (
        "ACTIVE_CURRENT_PREFIX"
    )
    assert event["actionability"]["status"] == "RESEARCH_ONLY"
    assert event["trigger"]["status"] == "BLOCKED"


def test_second_sell_mirrors_realtime_anchor_and_first_return_contract() -> None:
    from chan_bsp.events import source_fingerprint
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    buy_bundle, buy_anchor = _second_bundle()
    bundle = _mirror_buy_sell_bundle(buy_bundle)
    l0 = bundle["levels"]["L0"]["segments"]
    anchor = {
        **buy_anchor,
        "event_id": "first-sell-realtime",
        "event_revision": "sha256:first-sell",
        "bsp_code": "1S",
        "side": "sell",
        "critical_leg": {
            "source_fingerprint": source_fingerprint([l0[0]]),
            "root_l0_segment_indices": [1],
        },
    }
    anchor_envelope = _realtime_first_anchor_envelope(anchor, bundle)
    l0[-1]["is_sure"] = False

    assert (
        observe_prospective_second_class_setups(
            bundle=bundle,
            first_class_events=[],
            symbol="XAUUSD",
            base_level="1M",
            as_of_root_l0_idx=5,
            snapshot_revision="sha256:second-sell-no-anchor",
        )
        == []
    )

    events = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[anchor_envelope],
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=5,
        snapshot_revision="sha256:second-sell-active-l0",
        l0_macd_metrics_by_idx=_active_tail_metrics(
            bundle,
            previous_idx=3,
            terminal_idx=5,
            side="sell",
        ),
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "2S"
    assert event["anchor_first_event"]["bsp_code"] == "1S"
    assert event["structural_candidate"]["first_return_ordinal"] == 1
    assert event["readiness"]["status"] == "PROVISIONAL_L0_READY"
    assert event["locator_confirmation"]["terminal_leg_state"] == (
        "ACTIVE_CURRENT_PREFIX"
    )
    assert event["trigger"]["status"] == "BLOCKED"


def test_first_sell_watch_uses_live_second_center_without_promoting_tail() -> None:
    from chan_bsp.online.first_class_observer import (
        observe_prospective_first_class_setups,
    )

    events = observe_prospective_first_class_setups(
        bundle=_first_bundle(),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=9,
        snapshot_revision="sha256:first-watch",
    )
    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "1S"
    assert event["structural_candidate"]["price_extreme_break"] is True
    assert event["readiness"]["status"] == "PROSPECTIVE_TAIL_WATCH"
    assert event["trigger"]["status"] == "BLOCKED"


def test_first_sell_exposes_active_l0_divergence_without_formal_trigger() -> None:
    from chan_bsp.online.first_class_observer import (
        observe_prospective_first_class_setups,
    )

    bundle = _first_bundle()
    bundle["levels"]["L0"]["segments"][-1]["is_sure"] = False
    events = observe_prospective_first_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=9,
        snapshot_revision="sha256:first-active-l0",
        l0_macd_metrics_by_idx=_active_tail_metrics(
            bundle,
            previous_idx=7,
            terminal_idx=9,
            side="sell",
        ),
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "1S"
    assert event["formal_bsp"] is False
    assert event["readiness"]["status"] == "PROVISIONAL_L0_READY"
    assert event["locator_confirmation"]["status"] == "CONFIRMED"
    assert event["locator_confirmation"]["terminal_leg_state"] == (
        "ACTIVE_CURRENT_PREFIX"
    )
    assert event["actionability"]["status"] == "RESEARCH_ONLY"
    assert event["trigger"]["status"] == "BLOCKED"


def test_first_buy_mirrors_live_trend_and_active_l0_contract() -> None:
    from chan_bsp.online.first_class_observer import (
        observe_prospective_first_class_setups,
    )

    bundle = _mirror_buy_sell_bundle(_first_bundle())
    bundle["levels"]["L0"]["segments"][-1]["is_sure"] = False
    events = observe_prospective_first_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=9,
        snapshot_revision="sha256:first-buy-active-l0",
        l0_macd_metrics_by_idx=_active_tail_metrics(
            bundle,
            previous_idx=7,
            terminal_idx=9,
            side="buy",
        ),
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "1B"
    assert event["structural_candidate"]["trend_direction"] == "down"
    assert event["structural_candidate"]["price_extreme_break"] is True
    assert event["readiness"]["status"] == "PROVISIONAL_L0_READY"
    assert event["locator_confirmation"]["status"] == "CONFIRMED"
    assert event["locator_confirmation"]["terminal_leg_state"] == (
        "ACTIVE_CURRENT_PREFIX"
    )
    assert event["trigger"]["status"] == "BLOCKED"


def test_first_sell_watch_accepts_real_boundary_pending_parent_shape() -> None:
    from chan_bsp.online.first_class_observer import (
        observe_prospective_first_class_setups,
    )

    events = observe_prospective_first_class_setups(
        bundle=_first_pending_parent_bundle(),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=9,
        snapshot_revision="sha256:first-pending-parent-watch",
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "1S"
    assert event["formal_bsp"] is False
    assert event["structural_candidate"]["parent_scope"]["binding"] == (
        "official_boundary_pending_parent_provenance"
    )
    assert event["readiness"]["status"] == "PROSPECTIVE_TAIL_WATCH"
    assert event["trigger"]["status"] == "BLOCKED"
    assert event["delivery"]["status"] == "BLOCKED"


def test_first_sell_watch_rejects_corrupt_pending_parent_fingerprint() -> None:
    from chan_bsp.online.first_class_observer import (
        observe_prospective_first_class_setups,
    )

    bundle = _first_pending_parent_bundle()
    bundle["centers_by_level"]["L1"][1]["parent_scope_fingerprint"] = (
        "sha256:corrupt"
    )

    events = observe_prospective_first_class_setups(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=9,
        snapshot_revision="sha256:first-corrupt-pending-parent",
    )

    assert events == []


def test_first_sell_watch_consumes_actual_delivery_pending_center_shape() -> None:
    from chan_bsp.online.first_class_observer import (
        observe_prospective_first_class_setups,
    )

    events = observe_prospective_first_class_setups(
        bundle=_first_pending_parent_bundle_from_delivery_builder(),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=11,
        snapshot_revision="sha256:first-delivery-integration",
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_code"] == "1S"
    assert event["structural_candidate"]["center_lifecycle_states"] == [
        "LIVE_TAIL_OPEN",
        "LIVE_TAIL_OPEN",
    ]
    assert event["structural_candidate"]["parent_scope"]["revocable"] is True
    assert event["actionability"]["status"] == "WATCH_ONLY"
    assert event["trigger"]["status"] == "BLOCKED"
