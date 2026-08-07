from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chan_bsp.movement_qualification import qualify_official_leg
from chan_bsp.semantics import engineering_semantic_mapping


def _segment(
    idx: int,
    direction: str,
    p1: float,
    p2: float,
    *,
    is_sure: bool = True,
) -> dict:
    return {
        "idx": idx,
        "t1": f"2026-01-01 00:{idx:02d}:00",
        "t2": f"2026-01-01 00:{idx + 1:02d}:00",
        "p1": p1,
        "p2": p2,
        "high": max(p1, p2),
        "low": min(p1, p2),
        "direction": direction,
        "dir": direction.upper(),
        "is_sure": is_sure,
        "source_root_l0_segment_indices": [idx],
    }


def _parent(
    *,
    idx: int,
    direction: str,
    children: list[dict],
    is_sure: bool = True,
    unit_type: str = "",
    single_segment_turn: bool = False,
) -> dict:
    roots = [root for child in children for root in child["source_root_l0_segment_indices"]]
    return {
        "idx": idx,
        "t1": children[0]["t1"],
        "t2": children[-1]["t2"],
        "p1": children[0]["p1"],
        "p2": children[-1]["p2"],
        "high": max(child["high"] for child in children),
        "low": min(child["low"] for child in children),
        "direction": direction,
        "dir": direction.upper(),
        "is_sure": is_sure,
        "unit_type": unit_type,
        "source_level": "L0",
        "source_level_local_indices": [child["idx"] for child in children],
        "source_root_l0_segment_indices": roots,
        "segment_count": len(children),
        "source_is_single_segment_turn": single_segment_turn,
        "single_segment_turn": single_segment_turn,
    }


def _center(
    *,
    parent_idx: int,
    core: list[int],
    zd: float,
    zg: float,
    lifecycle_state: str = "PARENT_BOUNDARY_NO_LEAVE",
) -> dict:
    return {
        "center_id": f"c-{parent_idx}-{'-'.join(map(str, core))}",
        "parent_level": "L1",
        "parent_segment_idx": parent_idx,
        "source_level": "L0",
        "core_segment_indices": core,
        "segment_indices": list(core),
        "end_seg_idx": core[-1],
        "zd": zd,
        "zg": zg,
        "lifecycle_state": lifecycle_state,
        "is_sure": True,
        "parent_is_sure": True,
        "terminal_child_is_sure": True,
        "eligible_for_leave_based_bsp": lifecycle_state == "LEFT_INSIDE_PARENT",
    }


def test_qualifies_confirmed_range_proxy_with_one_internal_official_center():
    children = [
        _segment(1, "down", 12, 8),
        _segment(2, "up", 8, 10),
        _segment(3, "down", 10, 7),
        _segment(4, "up", 7, 9),
        _segment(5, "down", 9, 6),
    ]
    leg = _parent(idx=10, direction="down", children=children)
    centers = {"L0": {"centers": [_center(parent_idx=10, core=[2, 3, 4], zd=8, zg=9)]}}

    result = qualify_official_leg(
        leg,
        target_level="L1",
        levels={"L0": {"segments": children}, "L1": {"segments": [leg]}},
        centers_by_level=centers,
        as_of_root_l0_idx=5,
    )

    assert result["status"] == "QUALIFIED_PROXY"
    assert result["proxy_type"] == "range"
    assert result["completeness"] == "confirmed_closed_child_scope"
    assert result["confirmed_child_center_count"] == 1
    assert result["leave_qualified_child_center_count"] == 0
    assert result["claims_original_text_equivalence"] is False


def test_qualifies_trend_proxy_only_with_two_advancing_nonoverlap_centers():
    children = [
        _segment(1, "up", 1, 4),
        _segment(2, "down", 4, 2),
        _segment(3, "up", 2, 5),
        _segment(4, "down", 5, 3),
        _segment(5, "up", 3, 8),
        _segment(6, "down", 8, 6),
        _segment(7, "up", 6, 9),
        _segment(8, "down", 9, 7),
        _segment(9, "up", 7, 10),
    ]
    leg = _parent(idx=20, direction="up", children=children)
    centers = {
        "L0": {
            "centers": [
                _center(parent_idx=20, core=[2, 3, 4], zd=3, zg=4),
                _center(parent_idx=20, core=[6, 7, 8], zd=7, zg=8),
            ]
        }
    }

    result = qualify_official_leg(
        leg,
        target_level="L1",
        levels={"L0": children, "L1": [leg]},
        centers_by_level=centers,
        as_of_root_l0_idx=9,
    )

    assert result["status"] == "QUALIFIED_PROXY"
    assert result["proxy_type"] == "trend"
    assert result["advancing_nonoverlap_center_pair_count"] == 1


def test_short_three_child_walk_uses_official_endpoint_audit_exception():
    children = [
        _segment(1, "up", 10, 12),
        _segment(2, "down", 12, 9),
        _segment(3, "up", 9, 13),
    ]
    leg = _parent(idx=30, direction="up", children=children)

    result = qualify_official_leg(
        leg,
        target_level="L1",
        levels={"L0": children, "L1": [leg]},
        centers_by_level={
            "L0": [_center(parent_idx=30, core=[1, 2, 3], zd=10, zg=12)]
        },
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "QUALIFIED_PROXY"
    assert result["proxy_type"] == "range"
    assert result["endpoint_audit_status"] == "short_walk_not_required"


def test_higher_level_endpoint_audit_uses_visual_child_endpoints_like_official_audit():
    children = [
        _segment(1, "up", 1, 4),
        _segment(2, "down", 4, 2),
        _segment(3, "up", 2, 5),
        _segment(4, "down", 5, 3),
        _segment(5, "up", 3, 6),
    ]
    # Higher-level official audit intentionally ignores the child segment's
    # full high/low span and uses its visual p1/p2 endpoints.
    children[0]["low"] = 0
    children[-1]["high"] = 7
    leg = _parent(idx=40, direction="up", children=children)
    leg.update({"source_level": "L1", "p1": 1, "p2": 6, "low": 0, "high": 7})
    center = _center(parent_idx=40, core=[2, 3, 4], zd=3, zg=4)
    center.update({"parent_level": "L2", "source_level": "L1"})

    result = qualify_official_leg(
        leg,
        target_level="L2",
        levels={"L1": children, "L2": [leg]},
        centers_by_level={"L1": [center]},
        as_of_root_l0_idx=5,
    )

    assert result["status"] == "QUALIFIED_PROXY"
    assert result["endpoint_audit_status"] == "strict_both_endpoints"
    assert result["endpoint_basis"] == "visual_p1_p2_endpoints"


def test_fails_closed_for_pending_single_turn_incomplete_or_centerless_legs():
    base_children = [
        _segment(1, "down", 12, 8),
        _segment(2, "up", 8, 10),
        _segment(3, "down", 10, 7),
    ]
    center = _center(parent_idx=10, core=[1, 2, 3], zd=8, zg=10)
    levels = {"L0": base_children}
    centers = {"L0": [center]}

    pending = _parent(
        idx=10,
        direction="down",
        children=base_children,
        is_sure=False,
        unit_type="boundary_pending",
    )
    pending_result = qualify_official_leg(
        pending,
        target_level="L1",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=3,
    )
    assert pending_result["status"] == "UNQUALIFIED"
    assert "boundary_pending_is_not_complete" in pending_result["reasons"]

    single = _parent(
        idx=10,
        direction="down",
        children=[base_children[0]],
        single_segment_turn=True,
    )
    single_result = qualify_official_leg(
        single,
        target_level="L1",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=3,
    )
    assert single_result["status"] == "UNQUALIFIED"
    assert "single_segment_turn_engineering_exception" in single_result["reasons"]

    incomplete = _parent(idx=10, direction="down", children=base_children)
    incomplete["source_root_l0_segment_indices"] = [1, 3]
    incomplete_result = qualify_official_leg(
        incomplete,
        target_level="L1",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=3,
    )
    assert incomplete_result["status"] == "UNQUALIFIED"
    assert "direct_child_roots_do_not_exactly_cover_parent" in incomplete_result["reasons"]

    centerless_result = qualify_official_leg(
        _parent(idx=11, direction="down", children=base_children),
        target_level="L1",
        levels=levels,
        centers_by_level={"L0": []},
        as_of_root_l0_idx=3,
    )
    assert centerless_result["status"] == "UNQUALIFIED"
    assert "confirmed_child_center_missing" in centerless_result["reasons"]


def test_semantic_mapping_exposes_proxy_evidence_without_claiming_original_equivalence():
    children = [
        _segment(1, "down", 12, 8),
        _segment(2, "up", 8, 10),
        _segment(3, "down", 10, 7),
        _segment(4, "up", 7, 9),
        _segment(5, "down", 9, 6),
    ]
    leg = _parent(idx=10, direction="down", children=children)
    mapping = engineering_semantic_mapping(
        [("return_leg", leg)],
        target_level="L1",
        levels={"L0": children, "L1": [leg]},
        centers_by_level={
            "L0": [_center(parent_idx=10, core=[2, 3, 4], zd=8, zg=9)]
        },
        as_of_root_l0_idx=5,
    )

    assert mapping["status"] == "engineering_only"
    assert mapping["claims_original_text_equivalence"] is False
    assert mapping["target_legs_all_explicitly_qualified"] is False
    assert mapping["target_legs_all_official_proxy_qualified"] is True
    assert mapping["legs"][0]["movement_proxy_qualification"]["proxy_type"] == "range"
