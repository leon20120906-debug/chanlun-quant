from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

from ...io.models import SegmentRecord, ZSRecord

MovementItems = list[dict[str, Any]]


class LegacyRunner(Protocol):
    def __call__(
        self,
        source_segments: list[SegmentRecord],
        source_zs: list[ZSRecord],
        *,
        strict_center_module: Mapping[str, Any] | None = None,
        ) -> tuple[MovementItems, str]:
        ...


@dataclass(frozen=True)
class LegacyRuleDeps:
    group_zs_for_structure_movements: Callable[[list[ZSRecord]], list[tuple[str, list[ZSRecord]]]]
    find_extremum_boundary_segment_idx: Callable[..., int]
    pick_segments_in_window: Callable[..., list[SegmentRecord]]
    pick_segments_by_indices: Callable[[list[SegmentRecord], list[int]], list[SegmentRecord]]
    build_movement_segment: Callable[..., SegmentRecord]
    movement_meta: Callable[..., dict[str, Any]]
    movement_consolidation: str
    movement_trend_up: str
    movement_trend_down: str
    movement_none: str
    end_reason_structure_switch: str
    end_reason_structure_ongoing: str
    strict_rule_id: str

