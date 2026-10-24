"""Display-only parent lines for the live pending frontier; never recursive input."""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def pending_segment_preview(
    *,
    source_level: str,
    parent_level: str,
    formal_rows: Sequence[Mapping[str, Any]],
    watch_rows: Sequence[Mapping[str, Any]],
    parent_rows: Sequence[Mapping[str, Any]],
    root_rows: Sequence[Mapping[str, Any]],
    coordinate_context: Mapping[str, Any],
    color: str,
) -> list[dict[str, Any]]:
    """Show the pending extreme and the subsequent counter-direction movement.

    A diagnostic tail is usable only when it connects to the last official parent.
    Its first leg follows the first source segment, not the whole tail's net move.
    Ties retain the first extreme so repeated equal prices do not move the endpoint.
    The optional second line is an observation inside the same pending unit, not
    a newly completed parent or an additional recursive input.
    """
    for lane, rows in (("formal", formal_rows), ("watch", watch_rows)):
        context = ((coordinate_context.get(lane) or {}).get("levels") or {}).get(source_level) or {}
        units = [
            unit for unit in context.get("final_units") or []
            if unit.get("unit_type") == "boundary_pending"
            and unit.get("boundary_pending_side") in {"suffix", "both"}
        ]
        if len(units) != 1:
            continue
        unit = units[0]
        indices = list(unit.get("segment_indices") or [])
        by_idx = {int(row["idx"]): row for row in rows}
        if not indices or int(indices[0]) not in by_idx:
            continue
        first = by_idx[int(indices[0])]
        start_time = str(first.get("t1") or "").replace("T", " ").replace("-", ".")
        start_price = float(first["p1"])
        first_move = float(first["p2"]) - start_price
        if first_move == 0:
            continue
        direction = "up" if first_move > 0 else "down"
        if parent_rows:
            last = parent_rows[-1]
            if str(last.get("t2") or "").replace("T", " ").replace("-", ".") != start_time or abs(float(last["p2"]) - start_price) > 1e-8:
                continue
            if (float(last["p2"]) - float(last["p1"])) * first_move >= 0:
                continue
        roots = list(first.get("source_root_l0_segment_indices") or [])
        if not roots:
            continue
        end_time, end_price = start_time, start_price
        points: list[tuple[str, float]] = []
        for root in root_rows:
            root_identity = root.get("source_root_l0_segment_indices") or [root["idx"]]
            if int(root_identity[-1]) < int(roots[0]):
                continue
            for point in (1, 2):
                time = str(root.get(f"t{point}") or "").replace("T", " ").replace("-", ".")
                price = float(root[f"p{point}"])
                if time < start_time:
                    continue
                points.append((time, price))
                if (direction == "up" and price > end_price) or (direction == "down" and price < end_price):
                    end_time, end_price = time, price
        if end_time <= start_time or end_price == start_price:
            return []
        preview = [{
            "name": f"pending_{parent_level}",
            "t1": start_time, "p1": round(start_price, 8),
            "t2": end_time, "p2": round(end_price, 8),
            "color": color, "is_sure": False, "display_only": True,
            "line_style": "dash", "direction": direction,
            "source_level": source_level, "source_lane": lane,
            "source_final_unit_id": unit.get("final_unit_id"),
            "source_start_segment_idx": int(indices[0]),
            "endpoint_basis": "current_root_l0_endpoints",
        }]
        counter_time, counter_price = end_time, end_price
        for time, price in points:
            if time <= end_time:
                continue
            if (direction == "up" and price < counter_price) or (direction == "down" and price > counter_price):
                counter_time, counter_price = time, price
        observation_break = bool(
            counter_time > end_time
            and (
                counter_price < start_price
                if direction == "up" else counter_price > start_price
            )
        )
        hold = unit.get("endpoint_hold_evidence")
        preview[0].update({
            "waiting_for_new_structure": True,
            "waiting_point_count": sum(time > end_time for time, _price in points),
            "waiting_price_range": [
                round(min((price for _time, price in points), default=start_price), 8),
                round(max((price for _time, price in points), default=start_price), 8),
            ],
            "observation_break_origin_side": observation_break,
            "endpoint_hold_evidence_present": isinstance(hold, Mapping),
            "confirmed_source_extreme": (
                dict(hold.get("own_source_extreme") or {})
                if isinstance(hold, Mapping) else None
            ),
        })
        if observation_break:
            preview.append({
                **preview[0],
                "name": f"pending_{parent_level}_countermove",
                "t1": end_time, "p1": round(end_price, 8),
                "t2": counter_time, "p2": round(counter_price, 8),
                "direction": "down" if direction == "up" else "up",
                "preview_role": "countermove_breaks_pending_origin_observation_only",
                "anchor_preview_name": preview[0]["name"],
                "endpoint_basis": "root_counter_extreme_after_pending_extreme",
                "observation_break_origin_side": True,
            })
        return preview
    return []


def mt5_segment_display_revision_core(payload: Mapping[str, Any]) -> Any:
    """Keep old payload revisions readable; new revisions also bind live preview lines."""
    if "preview_segments" not in payload:
        return payload.get("segments") or []
    return {
        "segments": payload.get("segments") or [],
        "preview_segments": payload.get("preview_segments") or [],
    }
