from __future__ import annotations

from typing import Any, Mapping


def _collect_center_regions_from_layer(source_layer: Mapping[str, Any]) -> list[dict[str, Any]]:
    strict = dict(source_layer["data"]["meta"].get("strict_center_module") or {})
    l0_segments = {int(item["idx"]): item for item in source_layer["data"]["segments"]}
    regions: list[dict[str, Any]] = []
    for region in strict.get("center_regions") or []:
        indices = sorted({int(v) for v in region.get("internal_segment_indices") or [] if int(v) in l0_segments})
        if not indices:
            continue
        high = max(float(l0_segments[idx]["high"]) for idx in indices)
        low = min(float(l0_segments[idx]["low"]) for idx in indices)
        regions.append(
            {
                "region_id": int(region["region_id"]),
                "start_idx": int(indices[0]),
                "end_idx": int(indices[-1]),
                "high": float(high),
                "low": float(low),
                "level_decision": str(region.get("level_decision") or ""),
            }
        )
    regions.sort(key=lambda item: (item["start_idx"], item["end_idx"], item["region_id"]))
    return regions


def _collect_center_regions(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    return _collect_center_regions_from_layer(payload["layers"][0])


def _choose_region_for_l1_segment(
    segment: Mapping[str, Any],
    center_regions: list[dict[str, Any]],
    l0_segments: Mapping[int, Mapping[str, Any]],
) -> tuple[float, float, int | None, str | None]:
    start_idx = int(segment["source_begin_idx"])
    end_idx = int(segment["source_end_idx"])
    candidates = [
        item
        for item in center_regions
        if int(item["start_idx"]) <= start_idx and int(item["end_idx"]) >= end_idx
    ]
    if candidates:
        chosen = sorted(candidates, key=lambda item: (item["end_idx"] - item["start_idx"], item["region_id"]))[0]
        return (
            float(chosen["high"]),
            float(chosen["low"]),
            int(chosen["region_id"]),
            str(chosen.get("level_decision") or ""),
        )

    window_indices = [idx for idx in range(start_idx, end_idx + 1) if idx in l0_segments]
    if not window_indices:
        p1 = float(segment.get("p1", 0.0))
        p2 = float(segment.get("p2", 0.0))
        return max(p1, p2), min(p1, p2), None, None

    high = max(float(l0_segments[idx]["high"]) for idx in window_indices)
    low = min(float(l0_segments[idx]["low"]) for idx in window_indices)
    return high, low, None, None


def _build_shapes(
    l1_segments: list[dict[str, Any]],
    *,
    center_regions: list[dict[str, Any]],
    l0_segments: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    shapes: list[dict[str, Any]] = []
    for item in l1_segments:
        l1_idx = int(item["idx"])
        movement_type = str(item["movement_type"])
        start_idx = int(item["source_begin_idx"])
        end_idx = int(item["source_end_idx"])
        raw_p1 = float(item["p1"])
        raw_p2 = float(item["p2"])
        shape = {
            "l1_idx": l1_idx,
            "type": movement_type,
            "start_idx": start_idx,
            "end_idx": end_idx,
            "raw_price_start": raw_p1,
            "raw_price_end": raw_p2,
            "price_start": raw_p1,
            "price_end": raw_p2,
            "center_high": None,
            "center_low": None,
            "center_region_id": None,
            "center_region_level_decision": None,
            "trend_anchor_adjusted": False,
            "anchor_rule": None,
            "trend_extreme_adjusted": False,
            "trend_extreme_rule": None,
            "trend_window_high": None,
            "trend_window_low": None,
            "trend_joint_link_adjusted": False,
            "trend_joint_link_rule": None,
            "trend_joint_link_from_l1_idx": None,
            "trend_joint_link_old_start": None,
            "trend_joint_link_old_end": None,
            "left_center_l1_idx": None,
            "right_center_l1_idx": None,
            "merged_into_right_trend": False,
            "merged_target_l1_idx": None,
            "center_merge_rule": None,
            "merged_from_center_l1_indices": [],
            "source_l1_indices": [int(l1_idx)],
            "is_sure": bool(item.get("is_sure", False)),
        }

        if movement_type == "CONSOLIDATION":
            high, low, region_id, level_decision = _choose_region_for_l1_segment(
                item,
                center_regions=center_regions,
                l0_segments=l0_segments,
            )
            shape["center_high"] = float(high)
            shape["center_low"] = float(low)
            shape["center_region_id"] = region_id
            shape["center_region_level_decision"] = level_decision
        else:
            window_indices = [idx for idx in range(start_idx, end_idx + 1) if idx in l0_segments]
            if window_indices:
                shape["trend_window_high"] = float(max(float(l0_segments[idx]["high"]) for idx in window_indices))
                shape["trend_window_low"] = float(min(float(l0_segments[idx]["low"]) for idx in window_indices))
        shapes.append(shape)
    return shapes


def _apply_adjacent_center_anchor_rules(shapes: list[dict[str, Any]]) -> None:
    for idx, shape in enumerate(shapes):
        movement_type = str(shape.get("type") or "")
        if movement_type not in {"TREND_UP", "TREND_DOWN"}:
            continue
        left = shapes[idx - 1] if idx - 1 >= 0 else None
        right = shapes[idx + 1] if idx + 1 < len(shapes) else None

        left_is_center = bool(
            left is not None
            and str(left.get("type")) == "CONSOLIDATION"
            and left.get("center_high") is not None
            and left.get("center_low") is not None
        )
        right_is_center = bool(
            right is not None
            and str(right.get("type")) == "CONSOLIDATION"
            and right.get("center_high") is not None
            and right.get("center_low") is not None
        )

        adjusted = False
        if movement_type == "TREND_DOWN":
            if left_is_center:
                shape["price_start"] = float(left["center_high"])
                adjusted = True
            if right_is_center:
                shape["price_end"] = float(right["center_low"])
                adjusted = True

            if left_is_center and right_is_center:
                anchor_rule = "down_left_center_high_to_right_center_low"
            elif left_is_center:
                anchor_rule = "down_left_center_high"
            elif right_is_center:
                anchor_rule = "down_right_center_low"
            else:
                anchor_rule = None
        else:
            if left_is_center:
                shape["price_start"] = float(left["center_low"])
                adjusted = True
            if right_is_center:
                shape["price_end"] = float(right["center_high"])
                adjusted = True

            if left_is_center and right_is_center:
                anchor_rule = "up_left_center_low_to_right_center_high"
            elif left_is_center:
                anchor_rule = "up_left_center_low"
            elif right_is_center:
                anchor_rule = "up_right_center_high"
            else:
                anchor_rule = None

        shape["trend_anchor_adjusted"] = bool(adjusted)
        shape["anchor_rule"] = anchor_rule
        shape["left_center_l1_idx"] = int(left["l1_idx"]) if left_is_center else None
        shape["right_center_l1_idx"] = int(right["l1_idx"]) if right_is_center else None


def _merge_direction_switch_center_into_right_trend(shapes: list[dict[str, Any]]) -> None:
    trend_types = {"TREND_UP", "TREND_DOWN"}
    for idx in range(1, len(shapes) - 1):
        center = shapes[idx]
        if str(center.get("type")) != "CONSOLIDATION":
            continue
        if bool(center.get("merged_into_right_trend")):
            continue
        center_level_decision = str(center.get("center_region_level_decision") or "").upper()
        if center_level_decision == "L1":
            continue

        left = shapes[idx - 1]
        right = shapes[idx + 1]
        left_type = str(left.get("type"))
        right_type = str(right.get("type"))
        if left_type not in trend_types or right_type not in trend_types:
            continue
        if left_type == right_type:
            continue

        right["start_idx"] = int(left["end_idx"]) + 1
        right["price_start"] = float(left["price_end"])
        right["trend_anchor_adjusted"] = True
        merge_rule = "merge_center_to_right_when_neighbor_trend_direction_differs"
        anchor_rule = str(right.get("anchor_rule") or "")
        right["anchor_rule"] = f"{anchor_rule}|{merge_rule}" if anchor_rule else merge_rule
        merged_ids = list(right.get("merged_from_center_l1_indices") or [])
        merged_ids.append(int(center["l1_idx"]))
        right["merged_from_center_l1_indices"] = sorted({int(v) for v in merged_ids})
        right["source_l1_indices"] = sorted(
            {
                *[int(v) for v in right.get("source_l1_indices") or []],
                int(center["l1_idx"]),
            }
        )
        right["is_sure"] = bool(right.get("is_sure", False) and center.get("is_sure", False))

        center["merged_into_right_trend"] = True
        center["merged_target_l1_idx"] = int(right["l1_idx"])
        center["center_merge_rule"] = merge_rule


def _apply_trend_edge_extreme_rules(
    shapes: list[dict[str, Any]],
    *,
    l0_segments: Mapping[int, Mapping[str, Any]],
) -> None:
    for shape in shapes:
        movement_type = str(shape.get("type") or "")
        if movement_type not in {"TREND_UP", "TREND_DOWN"}:
            continue

        start_idx = int(shape["start_idx"])
        end_idx = int(shape["end_idx"])
        window_indices = [idx for idx in range(start_idx, end_idx + 1) if idx in l0_segments]
        if not window_indices:
            continue

        window_high = float(max(float(l0_segments[idx]["high"]) for idx in window_indices))
        window_low = float(min(float(l0_segments[idx]["low"]) for idx in window_indices))
        shape["trend_window_high"] = window_high
        shape["trend_window_low"] = window_low

        old_start = float(shape["price_start"])
        old_end = float(shape["price_end"])
        if movement_type == "TREND_UP":
            new_start = float(window_low)
            new_end = float(window_high)
            rule = "up_start=min_low_end=max_high"
        else:
            new_start = float(window_high)
            new_end = float(window_low)
            rule = "down_start=max_high_end=min_low"

        shape["price_start"] = new_start
        shape["price_end"] = new_end
        changed = (abs(old_start - new_start) > 1e-9) or (abs(old_end - new_end) > 1e-9)
        shape["trend_extreme_adjusted"] = bool(changed)
        shape["trend_extreme_rule"] = rule if changed else None


def _share_joint_extreme_between_adjacent_trends(shapes: list[dict[str, Any]]) -> None:
    trend_types = {"TREND_UP", "TREND_DOWN"}
    for left, right in zip(shapes, shapes[1:]):
        left_type = str(left.get("type") or "")
        right_type = str(right.get("type") or "")
        if left_type not in trend_types or right_type not in trend_types:
            continue

        left_end_price = float(left["price_end"])
        right_start_price = float(right["price_start"])
        left_end_old = left_end_price
        right_start_old = right_start_price
        right_start_idx_old = int(right["start_idx"])

        if left_type == "TREND_DOWN" and right_type == "TREND_UP":
            joint_price = float(min(left_end_price, right_start_price))
            link_rule = "joint_low_extreme_shared"
        elif left_type == "TREND_UP" and right_type == "TREND_DOWN":
            joint_price = float(max(left_end_price, right_start_price))
            link_rule = "joint_high_extreme_shared"
        elif left_type == "TREND_UP" and right_type == "TREND_UP":
            joint_price = float(max(left_end_price, right_start_price))
            link_rule = "joint_high_extreme_shared_same_direction_up"
        else:
            joint_price = float(min(left_end_price, right_start_price))
            link_rule = "joint_low_extreme_shared_same_direction_down"

        left["price_end"] = joint_price
        right["start_idx"] = int(left["end_idx"]) + 1
        right["price_start"] = joint_price

        changed = (
            abs(left_end_old - joint_price) > 1e-9
            or abs(right_start_old - joint_price) > 1e-9
            or right_start_idx_old != int(left["end_idx"]) + 1
        )
        if not changed:
            continue

        left["trend_joint_link_adjusted"] = True
        left["trend_joint_link_rule"] = link_rule
        left["trend_joint_link_from_l1_idx"] = int(right["l1_idx"])
        left["trend_joint_link_old_end"] = left_end_old
        left["trend_anchor_adjusted"] = True
        left_anchor_rule = str(left.get("anchor_rule") or "")
        left["anchor_rule"] = f"{left_anchor_rule}|{link_rule}" if left_anchor_rule else link_rule

        right["trend_joint_link_adjusted"] = True
        right["trend_joint_link_rule"] = link_rule
        right["trend_joint_link_from_l1_idx"] = int(left["l1_idx"])
        right["trend_joint_link_old_start"] = right_start_old
        right["trend_anchor_adjusted"] = True
        anchor_rule = str(right.get("anchor_rule") or "")
        right["anchor_rule"] = f"{anchor_rule}|{link_rule}" if anchor_rule else link_rule
