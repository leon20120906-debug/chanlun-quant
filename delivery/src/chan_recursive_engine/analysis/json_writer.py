from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .json_builders import (
    build_bsp_flow_export_payload,
    build_centers_export_payload,
    build_ea_signal_export_payload,
    build_mt5_center_payloads,
)

WriteJson = Callable[[Path, Any], Path]
CopyFile = Callable[[Path, Path], Path]


def build_display_payloads_for_export(
    *,
    stitched_full_segments: Mapping[str, Sequence[Mapping[str, Any]]],
    build_display_payload: Callable[[Sequence[Mapping[str, Any]]], dict[str, Any]],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    display_segments = {
        "L0": [dict(item) for item in stitched_full_segments["L0"]],
        "L1": [dict(item) for item in stitched_full_segments["L1"]],
        "L2": [dict(item) for item in stitched_full_segments["L2"]],
    }
    display_payloads = {
        "L0": build_display_payload(display_segments["L0"]),
        "L1": build_display_payload(display_segments["L1"]),
        "L2": build_display_payload(display_segments["L2"]),
        "L0_full": build_display_payload(stitched_full_segments["L0"]),
        "L1_full": build_display_payload(stitched_full_segments["L1"]),
        "L2_full": build_display_payload(stitched_full_segments["L2"]),
        "combined": build_display_payload(display_segments["L1"]),
        "combined_full": build_display_payload(stitched_full_segments["L1"]),
    }
    return display_segments, display_payloads


def write_mt5_symbol_level_exports(
    *,
    symbol: str,
    base_level: str,
    update_mode: str,
    payload: Mapping[str, Any],
    local_paths: Mapping[str, Path],
    provenance_paths: Mapping[str, Path],
    mt5_paths: Mapping[str, Path],
    display_segments: Mapping[str, Sequence[Mapping[str, Any]]],
    display_payloads: Mapping[str, Mapping[str, Any]],
    merged_rows: Sequence[Mapping[str, Any]],
    write_json_atomic: Callable[..., Path],
    copy_file_atomic: CopyFile,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    segment_provenance = dict(payload.get("segment_provenance") or {})
    segment_provenance.update(
        {
            "symbol": str(symbol),
            "base_level": str(base_level),
            "update_mode": str(update_mode or "full"),
            "scope": "recomputed_analysis_window",
            "geometry_source": "existing_mt5_projection_outputs",
            "drawing_json_schema": "segments_v2_with_is_sure",
        }
    )
    write_json_atomic(provenance_paths["segment_provenance"], segment_provenance, ensure_ascii=False, indent=2)
    write_json_atomic(
        provenance_paths["L1_groups"],
        {
            "schema_version": "mt5_l1_groups_v1",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "source_level": "L0",
            "target_level": "L1",
            "mappings": list(dict(segment_provenance.get("l1") or {}).get("mappings") or []),
            "mismatch_count": int(dict(segment_provenance.get("l1") or {}).get("mismatch_count") or 0),
            "mismatches": list(dict(segment_provenance.get("l1") or {}).get("mismatches") or []),
        },
        ensure_ascii=False,
        indent=2,
    )
    write_json_atomic(
        provenance_paths["L2_groups"],
        {
            "schema_version": "mt5_l2_groups_v1",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "source_level": "L1",
            "target_level": "L2",
            "mappings": list(dict(segment_provenance.get("l2") or {}).get("mappings") or []),
            "expanded_to_l0": list(segment_provenance.get("l2_expanded_to_l0") or []),
            "mismatch_count": int(dict(segment_provenance.get("l2") or {}).get("mismatch_count") or 0),
            "mismatches": list(dict(segment_provenance.get("l2") or {}).get("mismatches") or []),
        },
        ensure_ascii=False,
        indent=2,
    )
    if "centers" in provenance_paths:
        centers_payload = build_centers_export_payload(symbol=str(symbol), base_level=str(base_level), payload=payload)
        write_json_atomic(provenance_paths["centers"], centers_payload, ensure_ascii=False, indent=2)
        if "centers" in mt5_paths:
            copy_file_atomic(provenance_paths["centers"], mt5_paths["centers"])
    mt5_center_payloads = build_mt5_center_payloads(
        symbol=str(symbol),
        base_level=str(base_level),
        display_segments=display_segments,
    )
    for center_key, center_payload in mt5_center_payloads.items():
        if center_key in provenance_paths:
            write_json_atomic(provenance_paths[center_key], center_payload, ensure_ascii=False, indent=2)
            if center_key in mt5_paths:
                copy_file_atomic(provenance_paths[center_key], mt5_paths[center_key])

    bsp_flow_payload = build_bsp_flow_export_payload(
        symbol=str(symbol),
        base_level=str(base_level),
        provenance=segment_provenance,
        l0_segments=list(display_segments["L0"]),
        klines=merged_rows,
    )
    write_json_atomic(provenance_paths["bsp_flow"], bsp_flow_payload, ensure_ascii=False, indent=2)
    copy_file_atomic(provenance_paths["bsp_flow"], mt5_paths["bsp_flow"])

    ea_signal_payload = build_ea_signal_export_payload(
        symbol=str(symbol),
        base_level=str(base_level),
        bsp_flow_payload=bsp_flow_payload,
        l0_segments=list(display_segments["L0"]),
        klines=merged_rows,
    )
    write_json_atomic(provenance_paths["ea_signal"], ea_signal_payload, ensure_ascii=False, indent=2)
    copy_file_atomic(provenance_paths["ea_signal"], mt5_paths["ea_signal"])

    for key, payload_item in display_payloads.items():
        if key in local_paths:
            write_json_atomic(local_paths[key], payload_item, ensure_ascii=True, indent=2)
    for key in local_paths.keys():
        copy_file_atomic(local_paths[key], mt5_paths[key])

    return segment_provenance, bsp_flow_payload, ea_signal_payload
