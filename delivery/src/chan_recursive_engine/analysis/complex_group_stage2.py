from __future__ import annotations

# ============================================================================
# Re-export module: complex_group_stage2
#
# This module is kept as a thin re-export layer for backward compatibility.
# All logic lives in stage2_models.py (dataclasses, _Adapter classes) and
# stage2_operations.py (processing functions).
#
# Import paths such as:
#     from ...complex_group_stage2 import Stage2Center, split_complex_group_stage2
# continue to work unchanged.
# ============================================================================

# -- Public symbols (wildcard-importable) -----------------------------------
from .stage2_models import (  # noqa: F401
    CompletionSignal,
    L0TrendBlock,
    OverlapTransition,
    Stage2Center,
    Stage2GroupResult,
)
from .stage2_operations import (  # noqa: F401
    build_stage2_flags,
    classify_stage2_case,
    detect_center_expansion_gt9,
    detect_first_bs_point_completion,
    detect_first_completion_signal,
    detect_inter_center_full_range_overlap_then_balance,
    render_complex_group_stage2_markdown,
    run_complex_group_stage2_analysis,
    snap_completion_to_boundary,
    split_complex_group_stage2,
)

# -- Private symbols (explicit for backward compatibility) -------------------
from .stage2_models import (  # noqa: F401
    _COMPLEX_CENTER_MIN_SEG_COUNT,
    _AdapterBi,
    _AdapterKLU,
    _AdapterSeg,
    _AdapterZS,
    _float,
    _int,
    _ranges_overlap,
)
from .stage2_operations import (  # noqa: F401
    _BSP1_CONFIG,
    _build_adapters_for_prefix,
    _build_bsp1_config,
    _build_completion_signal_partition,
    _build_effective_centers,
    _build_ge9_center_extreme_signals,
    _build_overlap_analysis_centers,
    _center_first_direction,
    _center_range_text,
    _centers_have_disjoint_core_segments,
    _centers_have_disjoint_segment_indices,
    _detect_bsp1_on_prefix,
    _detect_overlap_analysis_centers_from_segments,
    _extend_ge9_boundary_with_innovation,
    _filter_centers,
    _filter_complex_centers,
    _find_extreme_outside_center_band,
    _find_first_boundary_for_down_center,
    _find_first_overlap_center_pair,
    _find_first_overlap_transition_pair,
    _find_first_relaxed_overlap_center_pair,
    _find_local_index,
    _find_non_reentry_leave_confirmation,
    _find_second_boundary_for_down_center,
    _find_second_boundary_for_ge9_center,
    _has_inter_center_overlap,
    _has_post_overlap_balance,
    _is_valid_l0_block,
    _load_flow_context,
    _local_extreme,
    _normalize_stage2_partition,
    _range_side_against_center_core,
    _refine_stage2_center,
    _reserve_overlap_startup_if_needed,
    _split_ge9_entry_if_needed,
    _split_has_center_ge9_case,
    _split_overlap_center_case,
)
