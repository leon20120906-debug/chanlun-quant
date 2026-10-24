from __future__ import annotations

# Compatibility facade for the MT5 display/export helper surface.
# Keep mt5_sync_engine importing from this module; implementation lives in
# narrower modules to avoid recreating one large helper bucket.

from mt5_sync_support.auxiliary import _build_auxiliary_exports
from mt5_sync_support.centers import (
    _build_center_layer_export_payload,
    _build_l1_centers_export_payload,
    _build_recent_l2_display_provenance,
    _display_segment_mapping,
    _segment_direction_for_center_export,
    _segment_low_high_for_center_export,
)
from mt5_sync_support.display_format import (
    _canonical_json,
    _format_mt5_time,
    build_display_payload,
    build_display_segments,
)
from mt5_sync_support.stitching import (
    canonicalize_sidepath_root_l0_indices,
    _continuity_issues,
    _dedupe_display_segments,
    _segment_end_dt,
    _segment_start_dt,
    _stitch_segments,
    normalize_sidepath_root_l0_segments,
)

__all__ = [
    "_build_auxiliary_exports",
    "_build_center_layer_export_payload",
    "_build_l1_centers_export_payload",
    "_build_recent_l2_display_provenance",
    "_canonical_json",
    "_continuity_issues",
    "_dedupe_display_segments",
    "_display_segment_mapping",
    "_format_mt5_time",
    "_segment_direction_for_center_export",
    "_segment_end_dt",
    "_segment_low_high_for_center_export",
    "_segment_start_dt",
    "_stitch_segments",
    "canonicalize_sidepath_root_l0_indices",
    "normalize_sidepath_root_l0_segments",
    "build_display_payload",
    "build_display_segments",
]
