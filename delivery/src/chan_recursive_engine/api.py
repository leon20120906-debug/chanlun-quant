from __future__ import annotations

from typing import Any, Iterable, Mapping

from .io.models import KlineRecord, LevelResult
from .levels import compute_level0_from_klines as _compute_level0
from .front_half import compute_level0_from_front_half_snapshot as _compute_level0_from_front_half_snapshot


def compute_level0_from_klines(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
    *,
    use_rust: bool = True,
) -> LevelResult:
    return _compute_level0(
        symbol=symbol, base_level=base_level, klines=klines, config=config, use_rust=use_rust
    )


def compute_level0_from_front_half_snapshot(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    snapshot: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> LevelResult:
    return _compute_level0_from_front_half_snapshot(
        symbol=symbol,
        base_level=base_level,
        klines=klines,
        snapshot=snapshot,
        config=config,
    )


def build_level0_segments_payload(level0: LevelResult) -> dict[str, Any]:
    data = level0.data.to_dict()
    return {
        "kind": "level0_segments",
        "level_id": level0.level_id,
        "depth": int(level0.depth),
        "source_level_id": level0.source_level_id,
        "stats": dict(level0.stats),
        **data,
    }


def build_level0_segments_payload_from_klines(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    level0 = compute_level0_from_klines(symbol=symbol, base_level=base_level, klines=klines, config=config)
    return build_level0_segments_payload(level0)


def compute_final_level_from_klines(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    *,
    target_depth: int = 1,
    max_depth: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_depth = max(1, int(target_depth))
    resolved_max_depth = max(int(max_depth) if max_depth is not None else resolved_depth, resolved_depth)
    if resolved_depth > 2:
        raise RuntimeError(f"final level L{resolved_depth} is not supported by the MT5-style flow")

    from .pipeline.alternating_group_flow import run_alternating_group_flow_from_l0_segments

    level0 = compute_level0_from_klines(symbol=symbol, base_level=base_level, klines=klines, config=config)
    source_segments = list(level0.data.to_dict()["segments"])
    flow = run_alternating_group_flow_from_l0_segments(
        source_segments=source_segments,
        enable_recursive_refinement=True,
        recursive_payload={
            "info": {
                "symbol": str(symbol),
                "base_level": str(base_level).upper(),
                "max_depth": int(resolved_max_depth),
            }
        },
    )
    if resolved_depth == 1:
        projection = dict(flow["l1_projection"])
        final_segments = list(projection["final_l1_segments"])
        adjacent_gap_count = int(projection["adjacent_segment_gap_count"])
        adjacent_gaps = list(projection["adjacent_segment_gaps"])
        level_id = f"{str(base_level).upper()}:L1"
        source_level_id = f"{str(base_level).upper()}:L0"
    else:
        projection = dict(flow["l2_projection"])
        final_segments = list(projection["final_l2_segments"])
        adjacent_gap_count = int(projection["adjacent_segment_gap_count"])
        adjacent_gaps = list(projection["adjacent_segment_gaps"])
        level_id = f"{str(base_level).upper()}:L2"
        source_level_id = f"{str(base_level).upper()}:L1"
    return {
        "level_id": level_id,
        "depth": int(resolved_depth),
        "source_level_id": source_level_id,
        "workflow_path_used": "mt5_alternating_group_flow",
        "segment_count": len(final_segments),
        "segments": final_segments,
        "segment_annotations": [],
        "adjacent_segment_gap_count": adjacent_gap_count,
        "adjacent_segment_gaps": adjacent_gaps,
        "continuity_check_passed": bool(adjacent_gap_count == 0),
        "extreme_joint_rule": "projected_group_extremes",
    }


def build_official_l0_to_l4_from_segments(
    segments: Iterable[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    previous_state: Mapping[str, Any] | None = None,
    force_full: bool = False,
) -> dict[str, Any]:
    """Stable authoritative L0-to-L4 entry for production callers.

    ``compute_final_level_from_klines`` above intentionally remains the
    historical L1/L2 API.  This explicitly named entry avoids silently
    changing that legacy contract while exposing the V8 side-path outcome.
    """

    from .production_api import build_authoritative_sidepath_outcome

    return build_authoritative_sidepath_outcome(
        list(segments),
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
    )
