from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from ..api import compute_level0_from_klines
from ..pipeline.alternating_group_flow import run_alternating_group_flow_from_l0_segments
from .json_builders import build_centers_export_payload
from .models import AnalysisResult, LayerArtifacts


def _level0_segments_from_rows(
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]],
    l0_builder: Callable[[Sequence[Mapping[str, Any]]], list[dict[str, Any]]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if l0_builder is not None:
        segments = [dict(item) for item in l0_builder(klines)]
        return segments, {"mode": "custom_l0_builder", "segment_count": len(segments)}
    level0 = compute_level0_from_klines(symbol=symbol, base_level=base_level, klines=list(klines))
    payload = level0.to_dict()
    segments = [dict(item) for item in payload["data"]["segments"]]
    return segments, {"mode": "compute_level0_from_klines", "segment_count": len(segments), "stats": dict(level0.stats)}


def run_symbol_analysis(
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]],
    max_depth: int = 2,
    recursive_refinement_enabled: bool = True,
    l0_builder: Callable[[Sequence[Mapping[str, Any]]], list[dict[str, Any]]] | None = None,
) -> AnalysisResult:
    """Run the existing compatibility L0 -> L1/L2 analysis flow for one symbol.

    This is a thin orchestration boundary. It intentionally does not change the
    trading rules or projection algorithms.
    """

    rows = [dict(item) for item in klines]
    l0_segments, l0_source = _level0_segments_from_rows(
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        klines=rows,
        l0_builder=l0_builder,
    )
    flow = run_alternating_group_flow_from_l0_segments(
        source_segments=l0_segments,
        ab_min_run_len=1,
        ab_confirm_opposite_len=1,
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
        enable_recursive_refinement=bool(recursive_refinement_enabled),
        recursive_payload={
            "info": {"symbol": str(symbol), "base_level": str(base_level).upper(), "max_depth": int(max_depth)},
            "layers": [],
        },
    )
    derived = dict(flow.get("_derived") or {})
    l1_projection = dict(flow.get("l1_projection") or {})
    l2_projection = dict(flow.get("l2_projection") or {})
    layers = LayerArtifacts(
        l0=[dict(item) for item in list(derived.get("l0_segments") or l0_segments)],
        l1=[dict(item) for item in list(l1_projection.get("final_l1_segments") or [])],
        l2=[dict(item) for item in list(l2_projection.get("final_l2_segments") or [])],
    )
    provenance = dict(flow.get("segment_provenance") or {})
    centers = build_centers_export_payload(symbol=str(symbol), base_level=str(base_level).upper(), payload=flow)
    return AnalysisResult(
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        klines=rows,
        layers=layers,
        pipeline_payload=flow,
        provenance=provenance,
        centers=centers,
        diagnostics={"l0_source": l0_source},
    )
