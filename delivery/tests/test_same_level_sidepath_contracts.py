from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.same_level_delivery import (
    _center_lifecycle_metadata,
    _rescan_centers_within_final_parent_segments,
    build_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.official_same_level_delivery import (
    prepare_official_same_level_bundle,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    derive_center_lifecycle_metadata,
    validate_l0_to_l4_sidepath_bundle,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
# This repository-relative regression capture has unverified external identity.
# Metadata pins its content digest and slice; no external endpoint claim is
# made by the lifecycle watch assertions.
LIFECYCLE_SOURCE = REPO_ROOT / "delivery" / "tests" / "fixtures" / "same_level_l1_minor_endpoint_regression.json"


def test_legacy_500_prefix_normalizes_closed_l0_rows_without_mutating_input() -> None:
    """Legacy proven-closed rows omit ``is_sure`` but remain formal evidence."""
    source_path = (
        REPO_ROOT
        / "artifacts"
        / "l0_trend_visualization"
        / "l0_four_center_dedup_containment_midpoint_trends_500.json"
    )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    rows = [dict(row) for row in source["segments"]]
    original = copy.deepcopy(rows)
    bundle = build_l0_to_l4_delivery(rows, symbol="XAUUSD", base_level="1M")
    prepared = prepare_official_same_level_bundle(bundle)
    validation = validate_l0_to_l4_sidepath_bundle(prepared)
    assert rows == original
    assert all(row.get("is_sure") is True for row in prepared["levels"]["L0"]["segments"])
    assert len(prepared["centers_by_level"]["L0"]) == 57
    assert len(prepared["centers_by_level"]["L3"]) == 0
    assert len(prepared["watch_centers_by_level"]["L3"]) == 0
    assert validation["passed"] is True


def test_unconfirmed_l0_tail_is_watch_only_without_index_or_provenance_drift() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    full_rows = [dict(row) for row in source["segments"]]
    for row in full_rows[-40:]:
        row["is_sure"] = False
    prefix_rows = [dict(row) for row in full_rows[:-40]]

    full_bundle = build_l0_to_l4_delivery(full_rows, symbol="XAUUSD", base_level="1M")
    prefix_bundle = build_l0_to_l4_delivery(prefix_rows, symbol="XAUUSD", base_level="1M")
    validation = validate_l0_to_l4_sidepath_bundle(full_bundle)

    formal_l0 = full_bundle["levels"]["L0"]["segments"]
    watch_l0 = full_bundle["watch_segments_by_level"]["L0"]
    mt5_l0 = full_bundle["mt5_segments_by_level"]["L0"]["segments"]
    assert validation["passed"] is True
    assert len(watch_l0) == len(full_rows)
    assert len(formal_l0) == len(prefix_rows)
    assert all(row.get("is_sure") is True for row in formal_l0)
    assert all(row.get("is_sure") is True for row in mt5_l0)
    assert all(row.get("is_sure") is False for row in watch_l0[-40:])
    assert [row["idx"] for row in formal_l0] == [row["idx"] for row in prefix_rows]
    assert [row["name"] for row in mt5_l0] == [f"seg{row['idx']}" for row in prefix_rows]
    assert full_bundle["centers_by_level"]["L0"] == prefix_bundle["centers_by_level"]["L0"]
    assert full_bundle["mt5_centers_by_level"]["L0"]["centers"] == prefix_bundle["mt5_centers_by_level"]["L0"]["centers"]


def _revision(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _lifecycle_case(
    *,
    leave_seg_idx: int | None,
    center_end: int = 3,
    parent_scope: tuple[int, ...] = (1, 2, 3),
    parent_is_global_last: bool = True,
    parent_is_sure: bool | None = True,
    parent_is_confirmed: bool | None = None,
    child_tail: int = 3,
    terminal_child_is_sure: bool | None = True,
) -> dict[str, object]:
    source_segments = [
        {"idx": idx, "is_sure": terminal_child_is_sure if idx == child_tail else True}
        for idx in range(1, child_tail + 1)
    ]
    parent = {
        "idx": 1,
        "is_sure": parent_is_sure,
        "source_level_local_indices": list(parent_scope),
    }
    return _center_lifecycle_metadata(
        center={
            "start_seg_idx": 1,
            "end_seg_idx": center_end,
            "segment_indices": list(range(1, center_end + 1)),
            "leave_seg_idx": leave_seg_idx,
        },
        parent=parent,
        source_segments=source_segments,
        parent_is_global_last=parent_is_global_last,
        parent_is_confirmed=parent_is_confirmed,
    )


def test_center_lifecycle_state_matrix_is_explicit_and_conservative() -> None:
    assert _lifecycle_case(leave_seg_idx=4, parent_scope=(1, 2, 3, 4))["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert _lifecycle_case(leave_seg_idx=None, parent_is_global_last=False)["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert _lifecycle_case(leave_seg_idx=None, child_tail=4)["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert _lifecycle_case(leave_seg_idx=None)["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert _lifecycle_case(leave_seg_idx=None, parent_is_sure=False)["lifecycle_state"] == "LIVE_TAIL_OPEN"
    live = _lifecycle_case(leave_seg_idx=None, terminal_child_is_sure=False)
    assert live["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert live["is_live_tail"] is False
    assert live["is_sure"] is False
    unknown = _lifecycle_case(leave_seg_idx=None, parent_is_sure=None, terminal_child_is_sure=None)
    assert unknown["lifecycle_state"] == "LIVE_TAIL_OPEN"
    assert unknown["parent_is_sure"] is None
    assert unknown["terminal_child_is_sure"] is None


def test_center_lifecycle_reconciles_across_real_prefix_snapshots() -> None:
    rows = json.loads(
        (
            REPO_ROOT
            / "rust_core"
            / "test_data"
            / "sync_test"
            / "_tmp.json"
        ).read_text(encoding="utf-8-sig")
    )["segments"]
    snapshots: dict[int, dict[str, object]] = {}
    for prefix in (17, 18, 19):
        source = [dict(row) for row in rows[:prefix]]
        source[-1]["is_sure"] = False
        bundle = build_l0_to_l4_delivery(source, symbol="XAUUSD", base_level="1M")
        assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
        target = next(
            center
            for center in bundle["watch_centers_by_level"]["L0"]
            if center["core_segment_indices"] == [12, 13, 14]
        )
        assert not any(
            center["center_id"] == target["center_id"]
            for center in bundle["mt5_centers_by_level"]["L0"]["centers"]
        )
        snapshots[prefix] = {
            "state": target["lifecycle_state"],
            "leave": target["leave_seg_idx"],
            "level_revision": bundle["manifest"]["watch_center_level_revisions"]["L0"],
            "mt5_revision": bundle["mt5_combined_display"]["revision"],
        }

    assert snapshots[17]["state"] == "LIVE_TAIL_OPEN"
    assert snapshots[17]["leave"] is None
    assert snapshots[18]["state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert snapshots[18]["leave"] is None
    assert snapshots[19]["state"] == "LIVE_TAIL_OPEN"
    assert snapshots[19]["leave"] == 18
    assert len({snapshot["level_revision"] for snapshot in snapshots.values()}) == 3
    assert len({snapshot["mt5_revision"] for snapshot in snapshots.values()}) == 3


def test_official_boundary_pending_parent_exposes_watch_only_live_center() -> None:
    segments = json.loads(LIFECYCLE_SOURCE.read_text(encoding="utf-8"))["segments"]

    live_bundle = build_l0_to_l4_delivery(
        segments[:40], symbol="XAUUSD", base_level="1M"
    )
    assert validate_l0_to_l4_sidepath_bundle(live_bundle)["passed"] is True
    assert live_bundle["levels"]["L2"]["segments"] == []
    live = next(
        center
        for center in live_bundle["watch_centers_by_level"]["L1"]
        if center["core_segment_indices"] == [2, 3, 4]
    )
    assert live["segment_indices"] == [2, 3, 4, 5]
    assert live["leave_seg_idx"] == 6
    assert live["lifecycle_state"] == "LIVE_TAIL_OPEN"
    assert live["scope_rule"] == (
        "rescan_from_scratch_inside_one_official_boundary_pending_parent"
    )
    assert live["parent_pending"] is True
    assert live["parent_is_sure"] is False
    assert live["is_sure"] is False
    assert live["eligible_for_leave_based_bsp"] is False
    assert live["parent_source_level_local_indices"] == list(range(1, 9))
    assert not any(
        center["center_id"] == live["center_id"]
        for center in live_bundle["mt5_centers_by_level"]["L1"]["centers"]
    )
    assert any(
        center["center_id"] == live["center_id"]
        for center in live_bundle["mt5_combined_display"]["watch_centers"]["L1"]
    )

    corrupt_live = copy.deepcopy(live_bundle)
    corrupt_live_center = next(
        center
        for center in corrupt_live["watch_centers_by_level"]["L1"]
        if center["core_segment_indices"] == [2, 3, 4]
    )
    corrupt_live_center["eligible_for_leave_based_bsp"] = True
    corrupt_live_center["parent_source_root_l0_segment_indices"] = (
        corrupt_live_center["parent_source_root_l0_segment_indices"][:-1]
    )
    # Watch rows are diagnostics, not contract inputs.  Their metadata remains
    # visible for observers, but mutation cannot make a formal/MT5 center.
    assert corrupt_live["centers_by_level"]["L1"] == []
    assert corrupt_live["mt5_centers_by_level"]["L1"]["centers"] == []

    # One additional atom is not enough bilateral context to finalize the
    # boundary parent.  The official suffix must remain pending rather than
    # repainting the center as a completed leave-based setup.
    immature_bundle = build_l0_to_l4_delivery(
        segments[:41], symbol="XAUUSD", base_level="1M"
    )
    assert validate_l0_to_l4_sidepath_bundle(immature_bundle)["passed"] is True
    immature_l1 = next(
        level
        for level in immature_bundle["analysis_report"]["levels"]
        if level["level"] == "L1"
    )
    assert any(
        unit.get("unit_type") == "boundary_pending"
        for unit in immature_l1["payload"]["final_units"]
    )
    immature_center = next(
        center
        for center in immature_bundle["watch_centers_by_level"]["L1"]
        if center["core_segment_indices"] == [2, 3, 4]
    )
    assert immature_center["lifecycle_state"] == "LIVE_TAIL_OPEN"
    assert immature_center["eligible_for_leave_based_bsp"] is False


def test_confirmed_direct_parent_is_not_downgraded_by_next_level_pending() -> None:
    # A separate mature-prefix fixture supplies bilateral context: the same
    # center has six source atoms, including an in-parent leave, and
    # the parent itself is final/sure.  This proves the production final-parent
    # rescan still exposes the real LEFT_INSIDE_PARENT semantics once context
    # exists; it does not weaken the pending-edge rule above.
    mature_points = [
        (100, 110, "up"),
        (110, 105, "down"),
        (105, 109, "up"),
        (109, 106, "down"),
        (106, 120, "up"),
        (120, 115, "down"),
        (115, 119, "up"),
        (119, 116, "down"),
        (116, 123, "up"),
    ]
    mature_source = [
        {
            "idx": idx,
            "direction": direction,
            "p1": p1,
            "p2": p2,
            "low": min(p1, p2),
            "high": max(p1, p2),
            "t1": f"2026-01-01 09:0{idx - 1}:00",
            "t2": f"2026-01-01 09:0{idx}:00",
            "source_level": "L1",
            "source_level_local_indices": [idx],
            "source_root_l0_segment_indices": [idx],
            "is_sure": True,
        }
        for idx, (p1, p2, direction) in enumerate(mature_points, start=1)
    ]
    mature_parent = [
        {
            "idx": 1,
            "direction": "up",
            "source_level_local_indices": list(range(1, 7)),
            "source_root_l0_segment_indices": list(range(1, 7)),
            "is_sure": True,
        },
        {
            "idx": 2,
            "direction": "up",
            "source_level_local_indices": list(range(7, 10)),
            "source_root_l0_segment_indices": list(range(7, 10)),
            "is_sure": True,
        },
    ]
    mature_centers = _rescan_centers_within_final_parent_segments(
        source_level="L1",
        parent_level="L2",
        source_segments=mature_source,
        parent_segments=mature_parent,
        # The next-level payload says neither direct parent has yet formed a
        # completed higher-level walk.  That must not downgrade either direct
        # parent, whose own explicit confirmation is already true.
        parent_level_payload={
            "final_units": [
                {"unit_type": "boundary_pending", "segment_indices": [1, 2]},
            ]
        },
    )
    mature = next(
        center
        for center in mature_centers
        if center["core_segment_indices"] == [2, 3, 4]
    )
    assert mature["leave_seg_idx"] is not None
    assert mature["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert mature["is_sure"] is True
    assert mature["scope_rule"] == (
        "rescan_from_scratch_inside_one_final_parent_segment"
    )
    assert mature.get("parent_pending") is not True
    assert mature["eligible_for_leave_based_bsp"] is True


def test_sidepath_contract_accepts_valid_bundle_and_rejects_corrupt_revision() -> None:
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:40]
    bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
    gate = bundle["manifest"]["quality_gate"]
    assert gate["business_baseline"] == "sidepath_accepted_rules"
    assert gate["main_flow_result_comparison_used_as_gate"] is False
    assert gate["sidepath_production_ready"] is True
    assert "promotable_to_main_flow" not in gate

    corrupt = copy.deepcopy(bundle)
    corrupt["levels"]["L0"]["revision"] = "sha256:broken"
    report = validate_l0_to_l4_sidepath_bundle(corrupt)
    assert report["passed"] is False
    assert "L0: revision mismatch" in report["errors"]


def test_sidepath_contract_canonicalizes_one_based_root_l0_provenance() -> None:
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:40]
    zero_based = []
    for source_idx, segment in enumerate(segments):
        row = dict(segment)
        row["idx"] = source_idx
        zero_based.append(row)

    bundle = build_l0_to_l4_delivery(zero_based, symbol="XAUUSD", base_level="1M")
    report = validate_l0_to_l4_sidepath_bundle(bundle)

    assert report["passed"] is True, report["errors"]
    l0_rows = bundle["levels"]["L0"]["segments"]
    assert [row["source_root_l0_segment_indices"] for row in l0_rows] == [
        [source_idx] for source_idx in range(1, len(zero_based) + 1)
    ]

    l0_by_local_idx = {int(row["idx"]): row for row in l0_rows}
    for parent in bundle["levels"]["L1"]["segments"]:
        expected_roots = [
            root_idx
            for child_idx in parent["source_level_local_indices"]
            for root_idx in l0_by_local_idx[int(child_idx)]["source_root_l0_segment_indices"]
        ]
        assert parent["source_root_l0_segment_indices"] == expected_roots


@pytest.mark.parametrize("raw_index_base", [0, 1])
def test_head_and_tail_pending_formal_l0_is_reindexed_without_root_compression(
    raw_index_base: int,
) -> None:
    """Formal local coordinates are dense while watch/root coordinates stay causal."""
    source = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:24]
    rows: list[dict[str, object]] = []
    for position, segment in enumerate(source, start=1):
        row = dict(segment)
        row["idx"] = position - 1 + raw_index_base
        row["is_sure"] = 3 <= position <= 20
        rows.append(row)

    bundle = build_l0_to_l4_delivery(rows, symbol="EURUSD", base_level="1M")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"] is True, validation["errors"]

    formal_l0 = bundle["levels"]["L0"]["segments"]
    assert [row["idx"] for row in formal_l0] == list(range(1, 19))
    assert [row["name"] for row in formal_l0] == [f"seg{idx}" for idx in range(1, 19)]
    assert [row["source_level_local_indices"] for row in formal_l0] == [
        [idx] for idx in range(3, 21)
    ]
    assert [row["source_root_l0_segment_indices"] for row in formal_l0] == [
        [idx] for idx in range(3, 21)
    ]

    watch_l0 = bundle["watch_segments_by_level"]["L0"]
    assert [row["idx"] for row in watch_l0] == list(range(1, 25))
    assert [row["is_sure"] for row in watch_l0] == [
        False,
        False,
        *([True] * 18),
        False,
        False,
        False,
        False,
    ]
    mt5_l0 = bundle["mt5_segments_by_level"]["L0"]["segments"]
    assert [row["name"] for row in mt5_l0] == [row["name"] for row in formal_l0]
    assert [row["is_sure"] for row in mt5_l0] == [True] * len(formal_l0)
    assert [(row["t1"], row["t2"], row["p1"], row["p2"]) for row in mt5_l0] == [
        (row["t1"], row["t2"], round(float(row["p1"]), 8), round(float(row["p2"]), 8))
        for row in formal_l0
    ]


def test_internal_false_l0_gap_remains_fail_closed() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:24]
    rows = [dict(row) for row in source]
    for position, row in enumerate(rows, start=1):
        row["idx"] = position
        row["is_sure"] = position != 10

    bundle = build_l0_to_l4_delivery(rows, symbol="EURUSD", base_level="1M")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"] is False
    assert "L0: root provenance is not globally dense" in validation["errors"]


def test_mt5_formal_center_times_bind_formal_segments_under_head_tail_pending() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:100]
    rows = [dict(row) for row in source]
    for position, row in enumerate(rows, start=1):
        row["idx"] = position
        row["is_sure"] = 3 <= position <= 95

    bundle = build_l0_to_l4_delivery(rows, symbol="EURUSD", base_level="1M")
    formal_segments = bundle["levels"]["L0"]["segments"]
    watch_segments = bundle["watch_segments_by_level"]["L0"]
    formal_centers = bundle["centers_by_level"]["L0"]
    mt5_centers = bundle["mt5_centers_by_level"]["L0"]["centers"]
    assert formal_centers
    assert len(mt5_centers) == len(formal_centers)

    for center, mt5_center in zip(formal_centers, mt5_centers):
        start_idx = int(center["start_seg_idx"])
        end_idx = int(center["end_seg_idx"])
        formal_start = formal_segments[start_idx - 1]
        formal_end = formal_segments[end_idx - 1]
        watch_start = watch_segments[start_idx - 1]
        watch_end = watch_segments[end_idx - 1]
        assert mt5_center["start_time"] == str(formal_start["t1"]).replace("-", ".")
        assert mt5_center["end_time"] == str(formal_end["t2"]).replace("-", ".")
        assert (mt5_center["start_time"], mt5_center["end_time"]) != (
            str(watch_start["t1"]).replace("-", "."),
            str(watch_end["t2"]).replace("-", "."),
        )


def test_validator_rejects_mt5_formal_center_time_boundary_drift() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:100]
    rows = [dict(row) for row in source]
    for position, row in enumerate(rows, start=1):
        row["idx"] = position
        row["is_sure"] = 3 <= position <= 95

    bundle = build_l0_to_l4_delivery(rows, symbol="EURUSD", base_level="1M")
    corrupted = copy.deepcopy(bundle)
    mt5_payload = corrupted["mt5_centers_by_level"]["L0"]
    mt5_payload["centers"][0]["start_time"] = "1970.01.01 00:00:00"
    mt5_payload["revision"] = _revision(mt5_payload["centers"])
    validation = validate_l0_to_l4_sidepath_bundle(corrupted)
    assert any(
        "L0 MT5 center 0: start_time disagrees with formal segment boundary" in error
        for error in validation["errors"]
    )


def test_sidepath_contract_rejects_broken_recursive_parent_child_mapping() -> None:
    # Keep a mature prefix so the corruption targets a real L2 child rather
    # than an empty/terminal level produced by a short fixture.
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:500]
    bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")

    wrong_source_level = copy.deepcopy(bundle)
    wrong_source_level["levels"]["L2"]["segments"][0]["source_level"] = "L0"
    wrong_source_level["levels"]["L2"]["revision"] = _revision(wrong_source_level["levels"]["L2"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(wrong_source_level)
    assert any("L2 segment 0: source_level must equal L1" in error for error in report["errors"])

    wrong_children = copy.deepcopy(bundle)
    row = wrong_children["levels"]["L2"]["segments"][0]
    row["source_level_local_indices"] = [value + 1 for value in row["source_level_local_indices"]]
    wrong_children["levels"]["L2"]["revision"] = _revision(wrong_children["levels"]["L2"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(wrong_children)
    assert any("L2 segment 0: child root union disagrees with parent roots" in error for error in report["errors"])

    unconfirmed = copy.deepcopy(bundle)
    unconfirmed["levels"]["L2"]["segments"][0]["is_sure"] = False
    unconfirmed["levels"]["L2"]["revision"] = _revision(unconfirmed["levels"]["L2"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(unconfirmed)
    assert any("L2 segment 0: recursive segment is not explicitly confirmed" in error for error in report["errors"])


def test_sidepath_contract_rejects_l0_root_gaps_and_corrupt_center_membership() -> None:
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:100]
    bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")

    root_gap = copy.deepcopy(bundle)
    last_l0 = root_gap["levels"]["L0"]["segments"][-1]
    last_l0["source_level_local_indices"] = [last_l0["source_level_local_indices"][0] + 1]
    last_l0["source_root_l0_segment_indices"] = [last_l0["source_root_l0_segment_indices"][0] + 1]
    root_gap["levels"]["L0"]["revision"] = _revision(root_gap["levels"]["L0"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(root_gap)
    assert any("L0: root provenance is not globally dense" in error for error in report["errors"])

    corrupt_center = copy.deepcopy(
        build_l0_to_l4_delivery(
            json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:500],
            symbol="XAUUSD",
            base_level="1M",
        )
    )
    center = corrupt_center["centers_by_level"]["L1"][0]
    center["segment_indices"] = [center["start_seg_idx"], center["end_seg_idx"]]
    center["segment_count"] = 2
    report = validate_l0_to_l4_sidepath_bundle(corrupt_center)
    assert any("L1 center 0: member indices must be contiguous and contain at least 3 segments" in error for error in report["errors"])

    missing_center_level = copy.deepcopy(bundle)
    missing_center_level["centers_by_level"].pop("L2")
    report = validate_l0_to_l4_sidepath_bundle(missing_center_level)
    assert "centers_by_level must contain exactly L0..L4" in report["errors"]


def test_l0_through_l3_centers_are_scoped_to_one_official_parent_unit() -> None:
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:500]
    bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")
    assert bundle["centers_by_level"]["L0"]
    assert bundle["centers_by_level"]["L1"]
    assert bundle["centers_by_level"]["L2"] == []
    assert len(bundle["watch_centers_by_level"]["L2"]) == 1
    # A single/two-atom probe under the unresolved L4 tail is diagnostic only:
    # it must never be published as a formal Chan center or MT5 center file.
    assert bundle["centers_by_level"]["L3"] == []
    assert len(bundle["watch_centers_by_level"]["L3"]) == 1
    assert bundle["watch_centers_by_level"]["L3"][0]["lifecycle_state"] == (
        "LIVE_TAIL_OPEN"
    )
    assert bundle["watch_centers_by_level"]["L3"][0]["parent_pending"] is True
    for level in ("L0", "L1", "L2", "L3", "L4"):
        assert all(
            not bool(center.get("watch_only"))
            and center.get("is_sure") is not False
            and len(center.get("segment_indices") or []) >= 3
            for center in bundle["centers_by_level"][level]
        )
        assert all(
            row.get("is_sure") is not False
            and not bool(row.get("watch_only"))
            for row in (bundle["mt5_centers_by_level"][level].get("centers") or [])
        )
    assert bundle["levels"]["L4"]["segments"] == []
    assert bundle["centers_by_level"]["L4"] == []
    assert bundle["mt5_centers_by_level"]["L4"]["center_count"] == 0
    assert bundle["mt5_centers_by_level"]["L4"]["centers"] == []
    assert bundle["manifest"]["center_scope_rules"] == {
        "L0": "rescan_from_scratch_inside_one_final_L1_segment",
        "L1": "rescan_from_scratch_inside_one_final_L2_segment",
        "L2": "rescan_from_scratch_inside_one_final_L3_segment",
        "L3": "rescan_from_scratch_inside_one_final_L4_segment",
        "L4": "unsupported_without_L5",
    }
    assert bundle["manifest"]["center_scope_status"] == {
        "L0": "strict_parent_scoped",
        "L1": "strict_parent_scoped",
        "L2": "strict_parent_scoped",
        "L3": "no_final_L4_parent",
        "L4": "unsupported_without_L5",
    }

    for child_level, parent_level in (("L0", "L1"), ("L1", "L2"), ("L2", "L3"), ("L3", "L4")):
        parent_scopes = [
            set(int(value) for value in parent.get("source_level_local_indices") or [])
            for parent in bundle["levels"][parent_level]["segments"]
        ]
        for center in bundle["centers_by_level"][child_level]:
            assert center["lifecycle_state"] in {
                "LEFT_INSIDE_PARENT",
                "PARENT_BOUNDARY_NO_LEAVE",
                "LIVE_TAIL_OPEN",
            }
            assert center["has_in_parent_leave"] is (center.get("leave_seg_idx") is not None)
            assert center["is_live_tail"] is (center["lifecycle_state"] == "LIVE_TAIL_OPEN")
            assert center["eligible_for_leave_based_bsp"] is (
                center["lifecycle_state"] == "LEFT_INSIDE_PARENT"
            )
            members = set(int(value) for value in center.get("segment_indices") or [])
            if center.get("parent_pending") is True:
                pending_scope = set(
                    int(value)
                    for value in center.get(
                        "parent_source_level_local_indices"
                    )
                    or []
                )
                assert members <= pending_scope
                assert center["lifecycle_state"] == "LIVE_TAIL_OPEN"
                assert center["eligible_for_leave_based_bsp"] is False
            else:
                containers = [
                    scope for scope in parent_scopes if members <= scope
                ]
                assert len(containers) == 1, (
                    f"{child_level} center {center.get('center_id')} crosses "
                    f"final {parent_level} boundaries: "
                    f"{center.get('start_seg_idx')}-"
                    f"{center.get('end_seg_idx')}"
                )

    corrupt_l0_parent = copy.deepcopy(bundle)
    l0_center = corrupt_l0_parent["centers_by_level"]["L0"][0]
    l0_center["parent_segment_idx"] = int(l0_center["parent_segment_idx"]) + 1
    report = validate_l0_to_l4_sidepath_bundle(corrupt_l0_parent)
    assert any(
        "L0 center 0: parent_segment_idx disagrees with final L1 containment" in error
        for error in report["errors"]
    )

    corrupt_parent = copy.deepcopy(bundle)
    center = corrupt_parent["centers_by_level"]["L1"][0]
    center["parent_segment_idx"] = int(center["parent_segment_idx"]) + 1
    report = validate_l0_to_l4_sidepath_bundle(corrupt_parent)
    assert any(
        "L1 center 0: parent_segment_idx disagrees with final L2 containment" in error
        for error in report["errors"]
    )

    for child_level, parent_level in (("L0", "L1"), ("L1", "L2"), ("L2", "L3")):
        crossing = copy.deepcopy(bundle)
        if not crossing["centers_by_level"].get(child_level):
            # A pending parent has no formal child center; its probe is tested
            # through the dedicated watch lane above.
            continue
        center = crossing["centers_by_level"][child_level][0]
        parent_rows = crossing["levels"][parent_level]["segments"] or crossing.get(
            "watch_segments_by_level", {}
        ).get(parent_level, [])
        owner = next(
            (
                parent
                for parent in parent_rows
                if set(int(value) for value in center["segment_indices"])
                <= set(int(value) for value in parent.get("source_level_local_indices") or [])
            ),
            None,
        )
        if owner is None:
            # Formal levels intentionally exclude unconfirmed terminal atoms;
            # a pending parent is scoped by its explicit watch metadata rather
            # than by a projected formal row.
            assert center.get("parent_pending") is True
            owner_end = max(
                int(value)
                for value in center.get("parent_source_level_local_indices") or []
            )
            containment_phrase = "official boundary-pending"
            containment_suffix = "parent"
        else:
            owner_end = max(int(value) for value in owner["source_level_local_indices"])
            containment_phrase = "final"
            containment_suffix = "segment"
        center["segment_indices"] = list(range(int(center["start_seg_idx"]), owner_end + 2))
        center["end_seg_idx"] = owner_end + 1
        center["segment_count"] = len(center["segment_indices"])
        center["leave_seg_idx"] = owner_end + 2
        report = validate_l0_to_l4_sidepath_bundle(crossing)
        assert any(
            f"{child_level} center 0: must be contained by exactly one {containment_phrase} {parent_level} {containment_suffix}" in error
            for error in report["errors"]
        )

    invalid_l3 = copy.deepcopy(bundle)
    fake_l3_center = copy.deepcopy(bundle["watch_centers_by_level"]["L2"][0])
    fake_l3_center["watch_only"] = False
    fake_l3_center["is_sure"] = True
    fake_l3_center.update({"source_level": "L3", "parent_level": "L4"})
    invalid_l3["centers_by_level"]["L3"] = [fake_l3_center]
    report = validate_l0_to_l4_sidepath_bundle(invalid_l3)
    assert any(
        "L3 center 0: must be contained by exactly one" in error
        and ("final L4 segment" in error or "official boundary-pending L4 parent" in error)
        for error in report["errors"]
    )

    wrong_metadata = copy.deepcopy(bundle)
    center = wrong_metadata["centers_by_level"]["L1"][0]
    center["parent_trend_id"] = int(center["parent_trend_id"]) + 1
    center["parent_direction"] = "down" if center["parent_direction"] == "up" else "up"
    report = validate_l0_to_l4_sidepath_bundle(wrong_metadata)
    assert any("parent_trend_id disagrees" in error for error in report["errors"])
    assert any("parent_direction disagrees" in error for error in report["errors"])

    leave_escape = copy.deepcopy(bundle)
    edge_center = next(
        center
        for center in leave_escape["centers_by_level"]["L1"]
        if center.get("leave_seg_idx") is None
    )
    edge_center["leave_seg_idx"] = int(edge_center["end_seg_idx"]) + 1
    report = validate_l0_to_l4_sidepath_bundle(leave_escape)
    assert any("leave segment escapes final L2 segment" in error for error in report["errors"])

    corrupt_mt5_center = copy.deepcopy(bundle)
    corrupt_mt5_center["mt5_centers_by_level"]["L0"]["centers"][0]["zd"] += 1.0
    report = validate_l0_to_l4_sidepath_bundle(corrupt_mt5_center)
    assert "L0 MT5 centers: revision mismatch" in report["errors"]
    assert "L0 MT5 center 0: zd mismatch" in report["errors"]

    corrupt_lifecycle = copy.deepcopy(bundle)
    current_lifecycle = corrupt_lifecycle["centers_by_level"]["L0"][0]["lifecycle_state"]
    corrupt_lifecycle["centers_by_level"]["L0"][0]["lifecycle_state"] = (
        "LIVE_TAIL_OPEN" if current_lifecycle != "LIVE_TAIL_OPEN" else "LEFT_INSIDE_PARENT"
    )
    report = validate_l0_to_l4_sidepath_bundle(corrupt_lifecycle)
    assert any("lifecycle metadata mismatch" in error for error in report["errors"])

    corrupt_mt5_lifecycle = copy.deepcopy(bundle)
    mt5_current_lifecycle = corrupt_mt5_lifecycle["mt5_centers_by_level"]["L0"]["centers"][0]["lifecycle_state"]
    corrupt_mt5_lifecycle["mt5_centers_by_level"]["L0"]["centers"][0]["lifecycle_state"] = (
        "LIVE_TAIL_OPEN" if mt5_current_lifecycle != "LIVE_TAIL_OPEN" else "LEFT_INSIDE_PARENT"
    )
    report = validate_l0_to_l4_sidepath_bundle(corrupt_mt5_lifecycle)
    assert any("lifecycle_state mismatch" in error for error in report["errors"])

    missing_mt5_center = copy.deepcopy(bundle)
    mt5_l0 = missing_mt5_center["mt5_centers_by_level"]["L0"]
    mt5_l0["centers"].pop()
    mt5_l0["center_count"] = len(mt5_l0["centers"])
    mt5_l0["revision"] = _revision(mt5_l0["centers"])
    center_limit = missing_mt5_center["mt5_combined_display"]["limits"]["centers"]
    missing_mt5_center["mt5_combined_display"]["centers"]["L0"] = mt5_l0["centers"][-center_limit:]
    missing_mt5_center["mt5_combined_display"]["counts"]["L0_centers"] = len(
        missing_mt5_center["mt5_combined_display"]["centers"]["L0"]
    )
    combined_core = {
        key: value
        for key, value in missing_mt5_center["mt5_combined_display"].items()
        if key != "revision"
    }
    missing_mt5_center["mt5_combined_display"]["revision"] = _revision(combined_core)
    generation = missing_mt5_center["mt5_generation"]
    generation["center_level_revisions"]["L0"] = mt5_l0["revision"]
    generation["combined_display_revision"] = missing_mt5_center["mt5_combined_display"]["revision"]
    generation_core = {key: value for key, value in generation.items() if key != "revision"}
    generation["revision"] = _revision(generation_core)
    report = validate_l0_to_l4_sidepath_bundle(missing_mt5_center)
    assert "L0 MT5 centers: row count disagrees with official centers" in report["errors"]


def test_sidepath_contract_rejects_abnormal_group_geometry_parity_and_late_mt5_rows() -> None:
    # The singleton and late-row corruption checks require the mature 500-seg
    # fixture, which deterministically materializes those source shapes.
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:500]
    bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")

    bad_direction = copy.deepcopy(bundle)
    row = bad_direction["levels"]["L1"]["segments"][0]
    row["direction"] = row["dir"] = "UP" if str(row["direction"]).lower() == "down" else "DOWN"
    bad_direction["levels"]["L1"]["revision"] = _revision(bad_direction["levels"]["L1"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(bad_direction)
    assert any("direction disagrees with endpoints" in error for error in report["errors"])

    even_group = copy.deepcopy(bundle)
    row = even_group["levels"]["L1"]["segments"][0]
    row["source_level_local_indices"] = row["source_level_local_indices"][:-1]
    row["segment_count"] = len(row["source_level_local_indices"])
    even_group["levels"]["L1"]["revision"] = _revision(even_group["levels"]["L1"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(even_group)
    assert any("even source segment count" in error for error in report["errors"])

    late_mt5_corruption = copy.deepcopy(bundle)
    assert len(late_mt5_corruption["mt5_segments_by_level"]["L0"]["segments"]) > 50
    del late_mt5_corruption["mt5_segments_by_level"]["L0"]["segments"][55]["p2"]
    late_mt5_corruption["mt5_segments_by_level"]["L0"]["revision"] = _revision(
        late_mt5_corruption["mt5_segments_by_level"]["L0"]["segments"]
    )
    report = validate_l0_to_l4_sidepath_bundle(late_mt5_corruption)
    assert any("L0 MT5 segment 55" in error and "p2" in error for error in report["errors"])

    invalid_singleton = copy.deepcopy(bundle)
    singleton = next(row for row in invalid_singleton["levels"]["L1"]["segments"] if row["segment_count"] == 1)
    singleton["single_segment_turn"] = False
    invalid_singleton["levels"]["L1"]["revision"] = _revision(invalid_singleton["levels"]["L1"]["segments"])
    report = validate_l0_to_l4_sidepath_bundle(invalid_singleton)
    assert any("unmarked single-segment turn" in error for error in report["errors"])

    inconsistent_combined = copy.deepcopy(bundle)
    inconsistent_combined["mt5_combined_display"]["segments"]["L0"].pop()
    core = {key: value for key, value in inconsistent_combined["mt5_combined_display"].items() if key != "revision"}
    inconsistent_combined["mt5_combined_display"]["revision"] = _revision(core)
    report = validate_l0_to_l4_sidepath_bundle(inconsistent_combined)
    assert any("L0 segments disagree with level payload" in error for error in report["errors"])

    mixed_generation = copy.deepcopy(bundle)
    mixed_generation["mt5_generation"]["segment_level_revisions"]["L2"] = "sha256:other-generation"
    generation_core = {key: value for key, value in mixed_generation["mt5_generation"].items() if key != "revision"}
    mixed_generation["mt5_generation"]["revision"] = _revision(generation_core)
    report = validate_l0_to_l4_sidepath_bundle(mixed_generation)
    assert "MT5 generation: L2 segment revision mismatch" in report["errors"]


def _nzdusd_l2_center_33_context() -> dict[str, object]:
    """Rebuild the NZDUSD L2 center-33 context from saved formal streams."""
    evidence = (
        REPO_ROOT
        / "var"
        / "ver9_v20_mt5_batch18"
        / "full"
        / "evidence"
        / "NZDUSD_KL_TYPE_K_1M"
        / "json"
    )
    l2 = json.loads((evidence / "NZDUSD_KL_TYPE_K_1M_L2_sidepath.json").read_text(encoding="utf-8"))
    l3 = json.loads((evidence / "NZDUSD_KL_TYPE_K_1M_L3_sidepath.json").read_text(encoding="utf-8"))
    centers = json.loads((evidence / "NZDUSD_KL_TYPE_K_1M_L2_centers_sidepath.json").read_text(encoding="utf-8"))
    parent = next(row for row in l3["segments"] if int(row["idx"]) == 44)
    center = next(row for row in centers["centers"] if int(row.get("center_id", -1)) == 33)
    return {
        "center": center,
        "parent": parent,
        "formal_children": l2["segments"],
        "watch_children": l2["watch_segments"],
        "parent_is_global_last": int(parent["idx"]) == max(int(row["idx"]) for row in l3["segments"]),
    }


def test_nzdusd_formal_lifecycle_uses_formal_child_tail_not_watch() -> None:
    ctx = _nzdusd_l2_center_33_context()
    parent = ctx["parent"]
    formal_tail = max(int(row["idx"]) for row in ctx["formal_children"])
    watch_tail = max(int(row["idx"]) for row in ctx["watch_children"])
    parent_tail = max(int(value) for value in parent["source_level_local_indices"])
    assert parent_tail == 308
    assert watch_tail == 308
    assert formal_tail == 309
    written = ctx["center"]
    assert written["start_seg_idx"] == 305
    assert written["end_seg_idx"] == 307
    assert written["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert written["parent_reaches_child_tail"] is False

    produced = derive_center_lifecycle_metadata(
        center=ctx["center"],
        parent=parent,
        source_segments=ctx["formal_children"],
        parent_is_global_last=True,
        parent_is_confirmed=True,
    )
    stale_watch = derive_center_lifecycle_metadata(
        center=ctx["center"],
        parent=parent,
        source_segments=ctx["watch_children"],
        parent_is_global_last=True,
        parent_is_confirmed=True,
    )
    assert produced["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert produced["parent_reaches_child_tail"] is False
    assert produced["is_live_tail"] is False
    assert produced["eligible_for_leave_based_bsp"] is True
    assert produced["is_sure"] is True
    assert stale_watch["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert stale_watch["parent_reaches_child_tail"] is True
    for field in (
        "lifecycle_state",
        "is_live_tail",
        "eligible_for_leave_based_bsp",
        "is_sure",
        "parent_reaches_child_tail",
        "has_in_parent_leave",
        "parent_is_global_last",
    ):
        assert produced[field] == written[field]


def test_center_lifecycle_none_is_not_false_and_leave_does_not_override_mutable() -> None:
    live_unconfirmed = _lifecycle_case(
        leave_seg_idx=4,
        parent_scope=(1, 2, 3, 4),
        parent_is_sure=False,
        child_tail=4,
    )
    assert live_unconfirmed["lifecycle_state"] == "LIVE_TAIL_OPEN"
    successor_children = [{"idx": idx, "is_sure": True} for idx in range(1, 6)]
    parent = {"source_level_local_indices": [1, 2, 3, 4], "is_sure": True}
    center = {"segment_indices": [1, 2, 3], "leave_seg_idx": 4}
    missing = derive_center_lifecycle_metadata(
        center=center,
        parent=parent,
        source_segments=successor_children,
        parent_is_global_last=True,
        parent_is_confirmed=None,
    )
    explicit_false = derive_center_lifecycle_metadata(
        center=center,
        parent=parent,
        source_segments=successor_children,
        parent_is_global_last=True,
        parent_is_confirmed=False,
    )
    assert missing["parent_reaches_child_tail"] is False
    assert missing["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert explicit_false["lifecycle_state"] == "LIVE_TAIL_OPEN"
    explicit_true_overrides_parent_false = _lifecycle_case(
        leave_seg_idx=None,
        parent_is_sure=False,
        parent_is_confirmed=True,
    )
    assert explicit_true_overrides_parent_false["lifecycle_state"] == (
        "PARENT_BOUNDARY_NO_LEAVE"
    )
    stable_leave = _lifecycle_case(
        leave_seg_idx=4,
        parent_scope=(1, 2, 3, 4),
        parent_is_global_last=False,
        child_tail=4,
    )
    stable_no_leave = _lifecycle_case(
        leave_seg_idx=None,
        parent_scope=(1, 2, 3),
        parent_is_global_last=False,
        child_tail=3,
    )
    assert stable_leave["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert stable_no_leave["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"


def test_validator_accepts_nzdusd_written_lifecycle_against_formal_child_stream() -> None:
    ctx = _nzdusd_l2_center_33_context()
    parent = ctx["parent"]
    produced = derive_center_lifecycle_metadata(
        center={k: ctx["center"].get(k) for k in ("segment_indices", "leave_seg_idx", "start_seg_idx", "end_seg_idx")},
        parent=parent,
        source_segments=ctx["formal_children"],
        parent_is_global_last=True,
        parent_is_confirmed=True,
    )
    assert produced["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert produced["parent_reaches_child_tail"] is False
