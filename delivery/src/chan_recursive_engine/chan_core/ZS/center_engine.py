from __future__ import annotations

import logging

LOGGER = logging.getLogger(__name__)

DEFAULT_MIN_CONFIRM_SEGMENTS = 4
DEFAULT_MIN_OVERLAP_RATIO = 0.20
DEFAULT_TREND_TERMINATION_WINDOW = 9

from .center_models import (
    CenterZSRecord,
    ParityGroupExtremeIntervalRecord,
    ParityNonOverlapGroupRecord,
    SegmentView,
    TrendSplitAnchorRecord,
    TrendSplitPipelineResult,
    TrendTerminationRecord,
)
from .center_detection import (
    detect_leave_direction,
    detect_triplet_zs,
    segment_in_zs,
)
from .center_layers import (
    build_zs_layers,
    build_zs_list,
    find_first_zs,
    find_next_zs,
)
from .center_parity import (
    adjust_parity_non_overlap_groups,
    build_parity_group_extreme_intervals,
    build_parity_non_overlap_groups,
)
from .center_trends import (
    build_trend_scoped_zs_list,
    build_trend_split_anchor_list,
    build_trend_split_pipeline,
    build_trend_termination_list,
)

__all__ = [
    "CenterZSRecord",
    "DEFAULT_MIN_CONFIRM_SEGMENTS",
    "DEFAULT_MIN_OVERLAP_RATIO",
    "DEFAULT_TREND_TERMINATION_WINDOW",
    "ParityGroupExtremeIntervalRecord",
    "ParityNonOverlapGroupRecord",
    "SegmentView",
    "TrendSplitAnchorRecord",
    "TrendSplitPipelineResult",
    "TrendTerminationRecord",
    "adjust_parity_non_overlap_groups",
    "build_parity_group_extreme_intervals",
    "build_parity_non_overlap_groups",
    "build_trend_scoped_zs_list",
    "build_trend_split_anchor_list",
    "build_trend_split_pipeline",
    "build_trend_termination_list",
    "build_zs_layers",
    "build_zs_list",
    "detect_leave_direction",
    "detect_triplet_zs",
    "find_first_zs",
    "find_next_zs",
    "segment_in_zs",
]
