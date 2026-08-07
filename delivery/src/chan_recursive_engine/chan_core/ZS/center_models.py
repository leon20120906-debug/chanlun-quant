from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SegmentView:
    """Unified segment view after field-name adaptation."""

    index: int
    start_time: Any
    end_time: Any
    start_price: float
    end_price: float
    high: float
    low: float
    direction: str


@dataclass
class CenterZSRecord:
    zs_id: int
    kind: str
    start_seg_index: int
    end_seg_index: int
    core_start_seg_index: int
    core_end_seg_index: int
    zg: float
    zd: float
    gg: float
    dd: float
    segment_count: int
    status: str = "open"
    leave_seg_index: int | None = None
    leave_direction: str | None = None
    confirm_seg_index: int | None = None
    confirm_reason: str | None = None
    source_start_pos: int = field(default=-1, repr=False, compare=False)
    source_end_pos: int = field(default=-1, repr=False, compare=False)
    overlap_ratio: float | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "zs_id": int(self.zs_id),
            "kind": self.kind,
            "start_seg_index": int(self.start_seg_index),
            "end_seg_index": int(self.end_seg_index),
            "core_start_seg_index": int(self.core_start_seg_index),
            "core_end_seg_index": int(self.core_end_seg_index),
            "zg": float(self.zg),
            "zd": float(self.zd),
            "gg": float(self.gg),
            "dd": float(self.dd),
            "segment_count": int(self.segment_count),
            "status": self.status,
            "leave_seg_index": None if self.leave_seg_index is None else int(self.leave_seg_index),
            "leave_direction": self.leave_direction,
            "confirm_seg_index": None if self.confirm_seg_index is None else int(self.confirm_seg_index),
            "confirm_reason": self.confirm_reason,
        }


@dataclass
class TrendTerminationRecord:
    trend_id: int
    origin_zs_id: int
    active_zs_id: int
    leave_seg_index: int
    leave_direction: str
    rebound_seg_index: int | None
    window_end_seg_index: int | None
    final_end_seg_index: int
    new_trend_start_seg_index: int
    final_end_reason: str
    extreme_seg_index: int | None = None
    reset_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "trend_id": int(self.trend_id),
            "origin_zs_id": int(self.origin_zs_id),
            "active_zs_id": int(self.active_zs_id),
            "leave_seg_index": int(self.leave_seg_index),
            "leave_direction": self.leave_direction,
            "rebound_seg_index": None if self.rebound_seg_index is None else int(self.rebound_seg_index),
            "window_end_seg_index": None if self.window_end_seg_index is None else int(self.window_end_seg_index),
            "final_end_seg_index": int(self.final_end_seg_index),
            "new_trend_start_seg_index": int(self.new_trend_start_seg_index),
            "final_end_reason": self.final_end_reason,
            "extreme_seg_index": None if self.extreme_seg_index is None else int(self.extreme_seg_index),
            "reset_count": int(self.reset_count),
        }


@dataclass
class TrendSplitAnchorRecord:
    anchor_seg_index: int
    source: str
    relation_direction: str | None = None
    pivot_point: str = "start"
    left_zs_id: int | None = None
    right_zs_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_seg_index": int(self.anchor_seg_index),
            "source": self.source,
            "relation_direction": self.relation_direction,
            "pivot_point": self.pivot_point,
            "left_zs_id": None if self.left_zs_id is None else int(self.left_zs_id),
            "right_zs_id": None if self.right_zs_id is None else int(self.right_zs_id),
        }


@dataclass
class TrendSplitPipelineResult:
    base_confirmed_zs: list[CenterZSRecord]
    trend_terminations: list[TrendTerminationRecord]
    trend_scoped_confirmed_zs: list[CenterZSRecord]
    split_anchors: list[TrendSplitAnchorRecord]

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_confirmed_zs": [item.to_dict() for item in self.base_confirmed_zs],
            "trend_terminations": [item.to_dict() for item in self.trend_terminations],
            "trend_scoped_confirmed_zs": [item.to_dict() for item in self.trend_scoped_confirmed_zs],
            "split_anchors": [item.to_dict() for item in self.split_anchors],
        }


@dataclass
class ParityNonOverlapGroupRecord:
    group_id: int
    parity: str
    start_seg_index: int
    end_seg_index: int
    segment_indices: list[int]
    segment_count: int
    relation_sequence: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": int(self.group_id),
            "parity": self.parity,
            "start_seg_index": int(self.start_seg_index),
            "end_seg_index": int(self.end_seg_index),
            "segment_indices": [int(item) for item in self.segment_indices],
            "segment_count": int(self.segment_count),
            "relation_sequence": list(self.relation_sequence),
        }


@dataclass
class ParityGroupExtremeIntervalRecord:
    group_id: int
    parity: str
    high_seg_index: int
    low_seg_index: int
    high_price: float
    low_price: float
    interval_start_seg_index: int
    interval_end_seg_index: int
    interval_segment_count: int
    segment_indices: list[int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": int(self.group_id),
            "parity": self.parity,
            "high_seg_index": int(self.high_seg_index),
            "low_seg_index": int(self.low_seg_index),
            "high_price": float(self.high_price),
            "low_price": float(self.low_price),
            "interval_start_seg_index": int(self.interval_start_seg_index),
            "interval_end_seg_index": int(self.interval_end_seg_index),
            "interval_segment_count": int(self.interval_segment_count),
            "segment_indices": [int(item) for item in self.segment_indices],
        }


__all__ = [
    "CenterZSRecord",
    "ParityGroupExtremeIntervalRecord",
    "ParityNonOverlapGroupRecord",
    "SegmentView",
    "TrendSplitAnchorRecord",
    "TrendSplitPipelineResult",
    "TrendTerminationRecord",
]
