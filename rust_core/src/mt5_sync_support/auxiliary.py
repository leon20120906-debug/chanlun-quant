from __future__ import annotations

from typing import Sequence

from mt5_sync_support.centers import (
    _build_center_layer_export_payload,
    _build_l1_centers_export_payload,
)

def _build_auxiliary_exports(
    symbol: str,
    base_level: str,
    display_segments: dict[str, list[dict]],
    merged_rows: Sequence[dict],
    *,
    center_recent_l2_count: int = 10,
) -> dict[str, dict]:
    """Build structure-only auxiliary exports; legacy BSP/EA files are retired."""
    try:
        del merged_rows
        DEFAULT_RECENT_L2_SEGMENT_COUNT = 10
        center_recent_l2_count = max(1, int(center_recent_l2_count or DEFAULT_RECENT_L2_SEGMENT_COUNT))
        l1_centers = _build_l1_centers_export_payload(
            symbol=symbol, base_level=base_level,
            l1_segments=display_segments["L1"], l2_segments=display_segments["L2"],
            recent_l2_count=center_recent_l2_count,
        )
        l2_centers = _build_center_layer_export_payload(
            symbol=symbol, base_level=base_level, level="L2", segments=display_segments["L2"],
        )
        return {"L1_centers": l1_centers, "L2_centers": l2_centers}
    except Exception as exc:
        raise RuntimeError(f"failed to build required MT5 auxiliary exports: {exc}") from exc
