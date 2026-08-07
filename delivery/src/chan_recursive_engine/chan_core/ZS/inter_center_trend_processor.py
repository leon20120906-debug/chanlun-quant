from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from .center_engine import (
    ParityGroupExtremeIntervalRecord,
    ParityNonOverlapGroupRecord,
    build_parity_group_extreme_intervals,
    build_parity_non_overlap_groups,
)


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class InterCenterTrendConfig:
    """中枢间走势处理模块配置。"""

    min_group_segments: int = 2
    drop_single_segment_interval: bool = True
    merge_adjacent_groups_when_gap_is_one: bool = True
    absorb_two_gap_segments_into_next_group: bool = True


@dataclass
class InterCenterTrendProcessResult:
    raw_parity_groups: list[ParityNonOverlapGroupRecord]
    parity_groups: list[ParityNonOverlapGroupRecord]
    parity_extreme_intervals: list[ParityGroupExtremeIntervalRecord]

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_parity_group_count": len(self.raw_parity_groups),
            "expanded_parity_group_count": len(self.parity_groups),
            "parity_group_count": len(self.parity_groups),
            "parity_interval_count": len(self.parity_extreme_intervals),
            "raw_parity_groups": [item.to_dict() for item in self.raw_parity_groups],
            "parity_groups": [item.to_dict() for item in self.parity_groups],
            "parity_extreme_intervals": [item.to_dict() for item in self.parity_extreme_intervals],
        }


@dataclass
class InterCenterTrendRunResult:
    symbol: str
    window_start: datetime
    window_end: datetime
    days: int
    segment_count: int
    min_group_segments: int
    process: InterCenterTrendProcessResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "window": {
                "start": self.window_start.strftime("%Y-%m-%d %H:%M:%S"),
                "end": self.window_end.strftime("%Y-%m-%d %H:%M:%S"),
                "days": int(self.days),
            },
            "segment_count": int(self.segment_count),
            "min_group_segments": int(self.min_group_segments),
            **self.process.to_dict(),
        }


def _normalize_direction(raw: Any, p1: float, p2: float) -> str:
    text = str(raw or "").strip().lower()
    if text in {"up", "down"}:
        return text
    return "up" if float(p2) >= float(p1) else "down"


def load_window_segments_from_recursive_json(
    input_path: Path,
    days: int,
) -> tuple[list[dict[str, Any]], datetime, datetime]:
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    raw_segments = list(payload["layers"][0]["data"]["segments"])
    if not raw_segments:
        raise RuntimeError("input has no level-0 segments")

    fmt = "%Y-%m-%d %H:%M"
    end_dt = max(datetime.strptime(str(item["t2"]), fmt) for item in raw_segments)
    start_dt = end_dt - timedelta(days=int(days))
    picked = [item for item in raw_segments if datetime.strptime(str(item["t1"]), fmt) >= start_dt]
    if len(picked) < 3:
        raise RuntimeError("not enough segments in selected window")
    if len(picked) > 1:
        # drop tail segment to avoid unclosed/incomplete latest leg
        picked = picked[:-1]

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(picked):
        p1 = float(item.get("p1", 0.0))
        p2 = float(item.get("p2", 0.0))
        normalized.append(
            {
                "index": int(idx),
                "orig_index": int(item.get("idx", idx)),
                "begin_idx": int(item.get("begin_idx", idx * 10)),
                "end_idx": int(item.get("end_idx", idx * 10 + 9)),
                "start_time": item.get("t1"),
                "end_time": item.get("t2"),
                "start_price": p1,
                "end_price": p2,
                "high": float(item.get("high", max(p1, p2))),
                "low": float(item.get("low", min(p1, p2))),
                "direction": _normalize_direction(item.get("dir"), p1, p2),
            }
        )
    return normalized, start_dt, end_dt


def _is_opposite_direction(left: str, right: str) -> bool:
    a = str(left or "").strip().lower()
    b = str(right or "").strip().lower()
    return (a == "up" and b == "down") or (a == "down" and b == "up")


def expand_groups_with_adjacent_opposite_segments(
    groups: Sequence[ParityNonOverlapGroupRecord],
    segments: Sequence[dict[str, Any]],
) -> list[ParityNonOverlapGroupRecord]:
    by_index = {int(item["index"]): item for item in segments}
    expanded: list[ParityNonOverlapGroupRecord] = []
    for gid, group in enumerate(groups):
        indices = sorted({int(item) for item in group.segment_indices})
        if not indices:
            continue
        first_idx = int(indices[0])
        last_idx = int(indices[-1])
        first_seg = by_index.get(first_idx)
        last_seg = by_index.get(last_idx)

        prev_idx = first_idx - 1
        prev_seg = by_index.get(prev_idx)
        if first_seg is not None and prev_seg is not None:
            if _is_opposite_direction(str(first_seg.get("direction")), str(prev_seg.get("direction"))):
                indices.append(int(prev_idx))

        next_idx = last_idx + 1
        next_seg = by_index.get(next_idx)
        if last_seg is not None and next_seg is not None:
            if _is_opposite_direction(str(last_seg.get("direction")), str(next_seg.get("direction"))):
                indices.append(int(next_idx))

        indices = sorted(set(indices))
        # 固化规则：组合必须连续，不允许跳号。
        if indices:
            range_start = int(indices[0])
            range_end = int(indices[-1])
            indices = [idx for idx in range(range_start, range_end + 1) if idx in by_index]
        if not indices:
            continue
        expanded.append(
            ParityNonOverlapGroupRecord(
                group_id=int(gid),
                parity=str(group.parity),
                start_seg_index=int(indices[0]),
                end_seg_index=int(indices[-1]),
                segment_indices=[int(item) for item in indices],
                segment_count=len(indices),
                relation_sequence=list(group.relation_sequence),
            )
        )
    return expanded


def build_inter_center_trend_process(
    segments: Sequence[dict[str, Any]],
    *,
    config: InterCenterTrendConfig | None = None,
    logger: logging.Logger | None = None,
) -> InterCenterTrendProcessResult:
    active_logger = logger or LOGGER
    cfg = config or InterCenterTrendConfig()
    raw_groups = build_parity_non_overlap_groups(segments, min_group_segments=int(cfg.min_group_segments))
    groups = expand_groups_with_adjacent_opposite_segments(raw_groups, segments)
    intervals = build_parity_group_extreme_intervals(groups, segments)

    if cfg.drop_single_segment_interval:
        intervals = [item for item in intervals if int(item.interval_segment_count) > 1]
        valid_group_ids = {int(item.group_id) for item in intervals}
        groups = [item for item in groups if int(item.group_id) in valid_group_ids]

    if cfg.merge_adjacent_groups_when_gap_is_one or cfg.absorb_two_gap_segments_into_next_group:
        groups, intervals = refine_groups_with_inter_group_gap_rules(
            groups,
            intervals,
            segments,
            merge_gap_one=bool(cfg.merge_adjacent_groups_when_gap_is_one),
            absorb_gap_two=bool(cfg.absorb_two_gap_segments_into_next_group),
        )

    active_logger.info(
        "inter_center_trend_process: raw=%s expanded=%s intervals=%s",
        len(raw_groups),
        len(groups),
        len(intervals),
    )
    return InterCenterTrendProcessResult(
        raw_parity_groups=list(raw_groups),
        parity_groups=list(groups),
        parity_extreme_intervals=list(intervals),
    )


def _build_group_and_interval_from_range(
    *,
    group_id: int,
    parity: str,
    start_seg_index: int,
    end_seg_index: int,
    segments: Sequence[dict[str, Any]],
) -> tuple[ParityNonOverlapGroupRecord, ParityGroupExtremeIntervalRecord] | None:
    by_index = {int(item["index"]): item for item in segments}
    indices = [idx for idx in range(int(start_seg_index), int(end_seg_index) + 1) if idx in by_index]
    if len(indices) < 2:
        return None
    relation_sequence: list[str] = []
    for left_idx, right_idx in zip(indices, indices[1:]):
        left = by_index[int(left_idx)]
        right = by_index[int(right_idx)]
        if float(right["low"]) >= float(left["high"]):
            relation_sequence.append("up_gap")
        elif float(right["high"]) <= float(left["low"]):
            relation_sequence.append("down_gap")
        else:
            relation_sequence.append("non_overlap")

    group = ParityNonOverlapGroupRecord(
        group_id=int(group_id),
        parity=str(parity),
        start_seg_index=int(indices[0]),
        end_seg_index=int(indices[-1]),
        segment_indices=[int(item) for item in indices],
        segment_count=len(indices),
        relation_sequence=relation_sequence,
    )
    base_interval = build_parity_group_extreme_intervals([group], segments)
    if not base_interval:
        return None
    picked = base_interval[0]
    interval = ParityGroupExtremeIntervalRecord(
        group_id=int(group_id),
        parity=str(parity),
        high_seg_index=int(picked.high_seg_index),
        low_seg_index=int(picked.low_seg_index),
        high_price=float(picked.high_price),
        low_price=float(picked.low_price),
        interval_start_seg_index=int(indices[0]),
        interval_end_seg_index=int(indices[-1]),
        interval_segment_count=len(indices),
        segment_indices=[int(item) for item in indices],
    )
    return group, interval


def refine_groups_with_inter_group_gap_rules(
    groups: Sequence[ParityNonOverlapGroupRecord],
    intervals: Sequence[ParityGroupExtremeIntervalRecord],
    segments: Sequence[dict[str, Any]],
    *,
    merge_gap_one: bool = True,
    absorb_gap_two: bool = True,
) -> tuple[list[ParityNonOverlapGroupRecord], list[ParityGroupExtremeIntervalRecord]]:
    if not groups or not intervals:
        return list(groups), list(intervals)

    interval_by_gid = {int(item.group_id): item for item in intervals}
    items: list[dict[str, Any]] = []
    for group in groups:
        gid = int(group.group_id)
        interval = interval_by_gid.get(gid)
        if interval is None:
            continue
        items.append(
            {
                "parity": str(group.parity),
                "start": int(interval.interval_start_seg_index),
                "end": int(interval.interval_end_seg_index),
            }
        )
    if len(items) <= 1:
        rebuilt: list[tuple[ParityNonOverlapGroupRecord, ParityGroupExtremeIntervalRecord]] = []
        for idx, item in enumerate(items):
            one = _build_group_and_interval_from_range(
                group_id=idx,
                parity=str(item["parity"]),
                start_seg_index=int(item["start"]),
                end_seg_index=int(item["end"]),
                segments=segments,
            )
            if one is not None:
                rebuilt.append(one)
        return [item[0] for item in rebuilt], [item[1] for item in rebuilt]

    items.sort(key=lambda item: (int(item["start"]), int(item["end"])))
    idx = 0
    while idx < len(items) - 1:
        left = items[idx]
        right = items[idx + 1]
        gap_count = int(right["start"]) - int(left["end"]) - 1
        if merge_gap_one and gap_count == 1:
            left["end"] = int(right["end"])
            items.pop(idx + 1)
            continue
        if absorb_gap_two and gap_count == 2:
            right["start"] = int(left["end"]) + 1
        idx += 1

    rebuilt: list[tuple[ParityNonOverlapGroupRecord, ParityGroupExtremeIntervalRecord]] = []
    for new_gid, item in enumerate(items):
        one = _build_group_and_interval_from_range(
            group_id=int(new_gid),
            parity=str(item["parity"]),
            start_seg_index=int(item["start"]),
            end_seg_index=int(item["end"]),
            segments=segments,
        )
        if one is not None:
            rebuilt.append(one)

    return [item[0] for item in rebuilt], [item[1] for item in rebuilt]


def run_inter_center_trend_from_recursive_json(
    input_path: Path,
    *,
    days: int = 14,
    symbol: str = "XAUUSD",
    config: InterCenterTrendConfig | None = None,
    output_json: Path | None = None,
    logger: logging.Logger | None = None,
) -> InterCenterTrendRunResult:
    active_logger = logger or LOGGER
    cfg = config or InterCenterTrendConfig()
    segments, start_dt, end_dt = load_window_segments_from_recursive_json(input_path, int(days))
    process_result = build_inter_center_trend_process(segments, config=cfg, logger=active_logger)
    result = InterCenterTrendRunResult(
        symbol=str(symbol),
        window_start=start_dt,
        window_end=end_dt,
        days=int(days),
        segment_count=len(segments),
        min_group_segments=int(cfg.min_group_segments),
        process=process_result,
    )
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return result


__all__ = [
    "InterCenterTrendConfig",
    "InterCenterTrendProcessResult",
    "InterCenterTrendRunResult",
    "build_inter_center_trend_process",
    "expand_groups_with_adjacent_opposite_segments",
    "load_window_segments_from_recursive_json",
    "refine_groups_with_inter_group_gap_rules",
    "run_inter_center_trend_from_recursive_json",
]
