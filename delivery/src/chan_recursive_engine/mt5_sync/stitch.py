from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Mapping, Sequence


def dedupe_display_segments(
    segments: Sequence[Mapping[str, Any]],
    *,
    parse_segment_time_text: Callable[[Any], datetime],
) -> list[dict[str, Any]]:
    unique: dict[tuple[str, str, float, float], dict[str, Any]] = {}
    for raw in segments:
        item = dict(raw)
        key = (
            str(item.get("t1") or ""),
            str(item.get("t2") or ""),
            round(float(item.get("p1", 0.0) or 0.0), 8),
            round(float(item.get("p2", 0.0) or 0.0), 8),
        )
        unique[key] = item
    return sorted(unique.values(), key=lambda item: (parse_segment_time_text(item.get("t1")), parse_segment_time_text(item.get("t2"))))


def find_display_segment_continuity_gaps(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    ordered = [dict(item) for item in segments]
    for index in range(len(ordered) - 1):
        current = ordered[index]
        nxt = ordered[index + 1]
        current_t2 = str(current.get("t2") or "")
        next_t1 = str(nxt.get("t1") or "")
        current_p2 = round(float(current.get("p2", 0.0) or 0.0), 8)
        next_p1 = round(float(nxt.get("p1", 0.0) or 0.0), 8)
        if current_t2 == next_t1 and current_p2 == next_p1:
            continue
        gaps.append({"index": int(index), "current_t2": current_t2, "current_p2": current_p2, "next_t1": next_t1, "next_p1": next_p1})
    return gaps


def build_continuity_report_by_layer(segments_by_layer: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, dict[str, Any]]:
    report: dict[str, dict[str, Any]] = {}
    for layer, segments in segments_by_layer.items():
        gaps = find_display_segment_continuity_gaps(segments)
        report[str(layer)] = {
            "gap_count": int(len(gaps)),
            "passed": bool(len(gaps) == 0),
            "first_gap": dict(gaps[0]) if gaps else None,
            "gaps": [dict(item) for item in gaps],
        }
    return report


def continuity_gap_key(gap: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        int(gap.get("index") or 0),
        str(gap.get("current_t2") or ""),
        round(float(gap.get("current_p2", 0.0) or 0.0), 8),
        str(gap.get("next_t1") or ""),
        round(float(gap.get("next_p1", 0.0) or 0.0), 8),
    )


def new_continuity_issue_layers(
    current_report: Mapping[str, Mapping[str, Any]],
    previous_report: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    issue_layers: list[str] = []
    for layer_name, detail in current_report.items():
        if bool(detail.get("passed")):
            continue
        current_gaps = {continuity_gap_key(gap) for gap in list(detail.get("gaps") or [])}
        previous_gaps = {continuity_gap_key(gap) for gap in list(dict(previous_report.get(layer_name) or {}).get("gaps") or [])}
        if current_gaps - previous_gaps:
            issue_layers.append(str(layer_name))
    return issue_layers


def stitch_display_segments(
    previous_segments: Sequence[Mapping[str, Any]],
    recomputed_segments: Sequence[Mapping[str, Any]],
    *,
    requested_replace_start: datetime,
    parse_segment_time_text: Callable[[Any], datetime],
) -> tuple[list[dict[str, Any]], datetime | None]:
    if not recomputed_segments:
        return [dict(item) for item in previous_segments], None

    replace_tail = [dict(item) for item in recomputed_segments if parse_segment_time_text(item.get("t2")) >= requested_replace_start]
    if not replace_tail:
        return [dict(item) for item in previous_segments], None

    actual_replace_start = parse_segment_time_text(replace_tail[0].get("t1"))
    prefix = [dict(item) for item in previous_segments if parse_segment_time_text(item.get("t2")) <= actual_replace_start]
    if prefix and replace_tail:
        last_prefix = dict(prefix[-1])
        first_tail = dict(replace_tail[0])
        prefix_end_time = parse_segment_time_text(last_prefix.get("t2"))
        tail_start_time = parse_segment_time_text(first_tail.get("t1"))
        prefix_end_price = round(float(last_prefix.get("p2", 0.0) or 0.0), 8)
        tail_start_price = round(float(first_tail.get("p1", 0.0) or 0.0), 8)
        if prefix_end_time != tail_start_time or prefix_end_price != tail_start_price:
            bridge = None
            for raw_previous in previous_segments:
                candidate = dict(raw_previous)
                candidate_start_time = parse_segment_time_text(candidate.get("t1"))
                candidate_end_time = parse_segment_time_text(candidate.get("t2"))
                candidate_start_price = round(float(candidate.get("p1", 0.0) or 0.0), 8)
                if candidate_start_time == prefix_end_time and candidate_start_price == prefix_end_price and candidate_end_time > tail_start_time:
                    bridge = candidate
                    break
            if bridge is not None:
                bridge_end_time = parse_segment_time_text(bridge.get("t2"))
                prefix.append(bridge)
                replace_tail = [dict(item) for item in replace_tail if parse_segment_time_text(item.get("t1")) >= bridge_end_time]
    stitched = dedupe_display_segments([*prefix, *replace_tail], parse_segment_time_text=parse_segment_time_text)
    return stitched, actual_replace_start
