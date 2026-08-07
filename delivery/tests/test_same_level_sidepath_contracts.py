from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from chan_recursive_engine.pipeline.same_level_delivery import (
    _center_lifecycle_metadata,
    _rescan_centers_within_final_parent_segments,
    build_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"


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
    )


def test_center_lifecycle_state_matrix_is_explicit_and_conservative() -> None:
    assert _lifecycle_case(leave_seg_idx=4, parent_scope=(1, 2, 3, 4))["lifecycle_state"] == "LEFT_INSIDE_PARENT"
    assert _lifecycle_case(leave_seg_idx=None, parent_is_global_last=False)["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert _lifecycle_case(leave_seg_idx=None, child_tail=4)["lifecycle_state"] == "PARENT_BOUNDARY_NO_LEAVE"
    assert _lifecycle_case(leave_seg_idx=None)["lifecycle_state"] == "LIVE_TAIL_OPEN"
    assert _lifecycle_case(leave_seg_idx=None, parent_is_sure=False)["lifecycle_state"] == "LIVE_TAIL_OPEN"
    live = _lifecycle_case(leave_seg_idx=None, terminal_child_is_sure=False)
    assert live["lifecycle_state"] == "LIVE_TAIL_OPEN"
    assert live["is_live_tail"] is True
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
            for center in bundle["centers_by_level"]["L0"]
            if center["core_segment_indices"] == [12, 13, 14]
        )
        mt5_target = next(
            center
            for center in bundle["mt5_centers_by_level"]["L0"]["centers"]
            if center["center_id"] == target["center_id"]
        )
        assert mt5_target["lifecycle_state"] == target["lifecycle_state"]
        assert mt5_target["is_sure"] == target["is_sure"]
        snapshots[prefix] = {
            "state": target["lifecycle_state"],
            "leave": target["leave_seg_idx"],
            "level_revision": bundle["manifest"]["center_level_revisions"]["L0"],
            "mt5_revision": bundle["mt5_centers_by_level"]["L0"]["revision"],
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
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"]

    live_bundle = build_l0_to_l4_delivery(
        segments[:40], symbol="XAUUSD", base_level="1M"
    )
    assert validate_l0_to_l4_sidepath_bundle(live_bundle)["passed"] is True
    assert live_bundle["levels"]["L2"]["segments"] == []
    live = next(
        center
        for center in live_bundle["centers_by_level"]["L1"]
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
    mt5_live = next(
        center
        for center in live_bundle["mt5_centers_by_level"]["L1"]["centers"]
        if center["center_id"] == live["center_id"]
    )
    for field in (
        "parent_pending",
        "parent_pending_unit_id",
        "parent_pending_side",
        "parent_source_level_local_indices",
        "parent_source_root_l0_segment_indices",
        "parent_scope_fingerprint",
    ):
        assert mt5_live[field] == live[field]

    corrupt_mt5_live = copy.deepcopy(live_bundle)
    corrupt_mt5_live_center = next(
        center
        for center in corrupt_mt5_live["mt5_centers_by_level"]["L1"]["centers"]
        if center["center_id"] == live["center_id"]
    )
    corrupt_mt5_live_center["parent_scope_fingerprint"] = "sha256:broken"
    corrupt_mt5_live_report = validate_l0_to_l4_sidepath_bundle(corrupt_mt5_live)
    assert any(
        "L1 MT5 center" in error and "parent_scope_fingerprint mismatch" in error
        for error in corrupt_mt5_live_report["errors"]
    )

    corrupt_live = copy.deepcopy(live_bundle)
    corrupt_live_center = next(
        center
        for center in corrupt_live["centers_by_level"]["L1"]
        if center["core_segment_indices"] == [2, 3, 4]
    )
    corrupt_live_center["eligible_for_leave_based_bsp"] = True
    corrupt_live_center["parent_source_root_l0_segment_indices"] = (
        corrupt_live_center["parent_source_root_l0_segment_indices"][:-1]
    )
    corrupt_report = validate_l0_to_l4_sidepath_bundle(corrupt_live)
    assert corrupt_report["passed"] is False
    assert any(
        "lifecycle metadata mismatch for eligible_for_leave_based_bsp"
        in error
        for error in corrupt_report["errors"]
    )
    assert any(
        "lifecycle metadata mismatch for "
        "parent_source_root_l0_segment_indices" in error
        for error in corrupt_report["errors"]
    )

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
        for center in immature_bundle["centers_by_level"]["L1"]
        if center["core_segment_indices"] == [2, 3, 4]
    )
    assert immature_center["lifecycle_state"] == "LIVE_TAIL_OPEN"
    assert immature_center["eligible_for_leave_based_bsp"] is False

    # A separate mature-prefix fixture supplies bilateral context: the same
    # center has six source atoms, including an in-parent leave at atom 6, and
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
        parent_level_payload={
            "final_units": [
                {"unit_type": "walk", "segment_indices": [1]},
                {"unit_type": "walk", "segment_indices": [2]},
            ]
        },
    )
    mature = next(
        center
        for center in mature_centers
        if center["core_segment_indices"] == [2, 3, 4]
    )
    assert mature["leave_seg_idx"] == 6
    assert mature["lifecycle_state"] == "LEFT_INSIDE_PARENT"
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


def test_sidepath_contract_rejects_broken_recursive_parent_child_mapping() -> None:
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:100]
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

    corrupt_center = copy.deepcopy(bundle)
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
    assert bundle["centers_by_level"]["L2"]
    assert len(bundle["centers_by_level"]["L3"]) == 1
    assert bundle["centers_by_level"]["L3"][0]["lifecycle_state"] == (
        "LIVE_TAIL_OPEN"
    )
    assert bundle["centers_by_level"]["L3"][0]["parent_pending"] is True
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
        center = crossing["centers_by_level"][child_level][0]
        owner = next(
            parent
            for parent in crossing["levels"][parent_level]["segments"]
            if set(int(value) for value in center["segment_indices"])
            <= set(int(value) for value in parent["source_level_local_indices"])
        )
        owner_end = max(int(value) for value in owner["source_level_local_indices"])
        center["segment_indices"] = list(range(int(center["start_seg_idx"]), owner_end + 2))
        center["end_seg_idx"] = owner_end + 1
        center["segment_count"] = len(center["segment_indices"])
        center["leave_seg_idx"] = owner_end + 2
        report = validate_l0_to_l4_sidepath_bundle(crossing)
        assert any(
            f"{child_level} center 0: must be contained by exactly one final {parent_level} segment" in error
            for error in report["errors"]
        )

    invalid_l3 = copy.deepcopy(bundle)
    fake_l3_center = copy.deepcopy(bundle["centers_by_level"]["L2"][0])
    fake_l3_center.update({"source_level": "L3", "parent_level": "L4"})
    invalid_l3["centers_by_level"]["L3"] = [fake_l3_center]
    report = validate_l0_to_l4_sidepath_bundle(invalid_l3)
    assert any(
        "L3 center 0: must be contained by exactly one final L4 segment" in error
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
    corrupt_lifecycle["centers_by_level"]["L0"][0]["lifecycle_state"] = "LEFT_INSIDE_PARENT"
    report = validate_l0_to_l4_sidepath_bundle(corrupt_lifecycle)
    assert any("lifecycle metadata mismatch" in error for error in report["errors"])

    corrupt_mt5_lifecycle = copy.deepcopy(bundle)
    corrupt_mt5_lifecycle["mt5_centers_by_level"]["L0"]["centers"][0]["lifecycle_state"] = "LEFT_INSIDE_PARENT"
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
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:100]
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
