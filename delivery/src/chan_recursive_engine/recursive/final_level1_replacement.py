from __future__ import annotations

from typing import Any


def _build_l1_center_replacement_paths(shapes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    paths: list[dict[str, Any]] = []
    trend_types = {"TREND_UP", "TREND_DOWN"}
    for idx, center in enumerate(shapes):
        if str(center.get("type") or "") != "CONSOLIDATION":
            continue
        if str(center.get("center_region_level_decision") or "").upper() != "L1":
            continue

        left = shapes[idx - 1] if idx - 1 >= 0 else None
        right = shapes[idx + 1] if idx + 1 < len(shapes) else None
        center_start_idx = float(int(center["start_idx"]))
        center_end_idx = float(int(center["end_idx"]) + 1)
        center_start_price = float(center.get("raw_price_start", center.get("price_start", center.get("center_low", 0.0))))
        center_end_price = float(center.get("raw_price_end", center.get("price_end", center.get("center_high", 0.0))))
        center_low = float(center["center_low"])
        center_high = float(center["center_high"])
        center_mid_idx = (center_start_idx + center_end_idx) / 2.0

        left_type = str(left.get("type") or "") if left is not None else ""
        right_type = str(right.get("type") or "") if right is not None else ""
        left_is_trend = left_type in trend_types
        right_is_trend = right_type in trend_types

        if left_is_trend:
            start_idx = float(int(left["end_idx"]) + 1)
            start_price = float(left["price_end"])
            start_role = "left_end"
        else:
            start_idx = center_start_idx
            start_price = center_start_price
            start_role = "center_left_edge"

        if right_is_trend:
            end_idx = float(int(right["start_idx"]))
            end_price = float(right["price_start"])
            end_role = "right_start"
        else:
            end_idx = center_end_idx
            end_price = center_end_price
            end_role = "center_right_edge"

        if left_is_trend and right_is_trend and left_type != right_type:
            if left_type == "TREND_UP" and right_type == "TREND_DOWN":
                pivot_price = center_low
                pivot_role = "center_bottom_mid"
            else:
                pivot_price = center_high
                pivot_role = "center_top_mid"
            points = [
                {"idx": start_idx, "price": start_price, "role": start_role},
                {"idx": center_mid_idx, "price": float(pivot_price), "role": pivot_role},
                {"idx": end_idx, "price": end_price, "role": end_role},
            ]
            mode = "diff_direction_two_lines"
        elif left_is_trend and right_is_trend and left_type == right_type:
            width = max(1.0, center_end_idx - center_start_idx)
            p1_idx = center_start_idx + width / 3.0
            p2_idx = center_start_idx + (2.0 * width / 3.0)
            if left_type == "TREND_UP":
                p1_price = center_low
                p2_price = center_high
            else:
                p1_price = center_high
                p2_price = center_low
            points = [
                {"idx": start_idx, "price": start_price, "role": start_role},
                {"idx": p1_idx, "price": float(p1_price), "role": "center_p1"},
                {"idx": p2_idx, "price": float(p2_price), "role": "center_p2"},
                {"idx": end_idx, "price": end_price, "role": end_role},
            ]
            mode = "same_direction_three_lines"
        else:
            anchor_trend = left_type if left_is_trend else right_type if right_is_trend else ""
            if anchor_trend == "TREND_UP":
                pivot_price = center_low
                pivot_role = "edge_center_bottom_mid"
            elif anchor_trend == "TREND_DOWN":
                pivot_price = center_high
                pivot_role = "edge_center_top_mid"
            else:
                pivot_price = (center_low + center_high) / 2.0
                pivot_role = "edge_center_mid"
            points = [
                {"idx": start_idx, "price": start_price, "role": start_role},
                {"idx": center_mid_idx, "price": float(pivot_price), "role": pivot_role},
                {"idx": end_idx, "price": end_price, "role": end_role},
            ]
            mode = "edge_forced_two_lines"

        paths.append(
            {
                "center_l1_idx": int(center["l1_idx"]),
                "center_region_id": (
                    None if center.get("center_region_id") is None else int(center["center_region_id"])
                ),
                "left_trend_l1_idx": (int(left["l1_idx"]) if left_is_trend else None),
                "right_trend_l1_idx": (int(right["l1_idx"]) if right_is_trend else None),
                "left_trend_type": left_type if left_is_trend else None,
                "right_trend_type": right_type if right_is_trend else None,
                "mode": mode,
                "segment_count": max(0, len(points) - 1),
                "points": points,
            }
        )
    return paths


def _build_current_center_replacement_lines(shapes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    trend_types = {"TREND_UP", "TREND_DOWN"}
    for idx, center in enumerate(shapes):
        if str(center.get("type") or "") != "CONSOLIDATION":
            continue
        if str(center.get("center_region_level_decision") or "").upper() == "L1":
            continue

        left = shapes[idx - 1] if idx - 1 >= 0 else None
        right = shapes[idx + 1] if idx + 1 < len(shapes) else None
        if left is None or right is None:
            continue
        left_type = str(left.get("type") or "")
        right_type = str(right.get("type") or "")
        if left_type not in trend_types or right_type not in trend_types:
            continue

        start_idx = float(int(left["end_idx"]) + 1)
        start_price = float(left["price_end"])
        end_idx = float(int(right["start_idx"]))
        end_price = float(right["price_start"])

        lines.append(
            {
                "center_l1_idx": int(center["l1_idx"]),
                "center_region_id": (
                    None if center.get("center_region_id") is None else int(center["center_region_id"])
                ),
                "left_trend_l1_idx": int(left["l1_idx"]),
                "right_trend_l1_idx": int(right["l1_idx"]),
                "start_idx": start_idx,
                "start_price": start_price,
                "end_idx": end_idx,
                "end_price": end_price,
            }
        )
    return lines


def _line_direction(start_price: float, end_price: float) -> str:
    if float(end_price) > float(start_price):
        return "up"
    if float(end_price) < float(start_price):
        return "down"
    return "flat"
