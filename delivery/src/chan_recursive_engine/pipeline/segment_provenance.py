from __future__ import annotations

from typing import Any, Mapping, Sequence


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _round_price(value: Any) -> float:
    return round(_float(value), 8)


def _segment_idx(segment: Mapping[str, Any], *, fallback: int) -> int:
    idx = _int(segment.get("idx"), 0)
    return idx if idx or "idx" in segment else int(fallback)


def _source_indices_from_group(
    *,
    group: Mapping[str, Any],
    source_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[int]:
    explicit = [int(v) for v in list(group.get("segment_indices") or []) if int(v) in source_by_idx]
    if explicit:
        return sorted(explicit)
    start_idx = _int(group.get("start_seg_idx"))
    end_idx = _int(group.get("end_seg_idx"), start_idx)
    if end_idx < start_idx:
        return []
    return [idx for idx in range(start_idx, end_idx + 1) if idx in source_by_idx]


def _source_range(
    *,
    source_by_idx: Mapping[int, Mapping[str, Any]],
    indices: Sequence[int],
) -> dict[str, Any]:
    selected = [source_by_idx[int(idx)] for idx in indices if int(idx) in source_by_idx]
    if not selected:
        return {"low": 0.0, "high": 0.0}
    return {
        "low": _round_price(min(_float(item.get("low"), min(_float(item.get("p1")), _float(item.get("p2")))) for item in selected)),
        "high": _round_price(max(_float(item.get("high"), max(_float(item.get("p1")), _float(item.get("p2")))) for item in selected)),
    }


def _anchor_point(
    *,
    source_by_idx: Mapping[int, Mapping[str, Any]],
    source_indices: Sequence[int],
    segment: Mapping[str, Any],
    group: Mapping[str, Any],
    side_name: str,
) -> dict[str, Any]:
    is_begin = side_name == "begin"
    default_idx = int(source_indices[0] if is_begin else source_indices[-1]) if source_indices else 0
    anchor_idx = _int(
        segment.get(f"projected_{side_name}_anchor_seg_idx"),
        _int(group.get(f"projected_{side_name}_anchor_seg_idx"), default_idx),
    )
    anchor_side = str(
        segment.get(f"projected_{side_name}_anchor_side")
        or group.get(f"projected_{side_name}_anchor_side")
        or ("p1" if is_begin else "p2")
    )
    if anchor_side not in {"p1", "p2"}:
        anchor_side = "p1" if is_begin else "p2"

    source = source_by_idx.get(anchor_idx) or source_by_idx.get(default_idx) or {}
    time_key = "t1" if anchor_side == "p1" else "t2"
    price_key = "p1" if anchor_side == "p1" else "p2"
    idx_key = "begin_idx" if anchor_side == "p1" else "end_idx"
    return {
        "source_seg_idx": int(anchor_idx),
        "side": anchor_side,
        "idx": _int(source.get(idx_key)),
        "time": str(source.get(time_key) or ""),
        "price": _round_price(source.get(price_key)),
        "anchor_in_source_path": bool(anchor_idx in set(int(v) for v in source_indices)),
    }


def _endpoint_checks(
    *,
    segment: Mapping[str, Any],
    source_indices: Sequence[int],
    source_range: Mapping[str, Any],
    begin_anchor: Mapping[str, Any],
    end_anchor: Mapping[str, Any],
) -> dict[str, Any]:
    begin_time_match = str(segment.get("t1") or "") == str(begin_anchor.get("time") or "")
    end_time_match = str(segment.get("t2") or "") == str(end_anchor.get("time") or "")
    begin_price_match = _round_price(segment.get("p1")) == _round_price(begin_anchor.get("price"))
    end_price_match = _round_price(segment.get("p2")) == _round_price(end_anchor.get("price"))
    high_match = _round_price(segment.get("high")) == _round_price(source_range.get("high"))
    low_match = _round_price(segment.get("low")) == _round_price(source_range.get("low"))
    return {
        "begin_anchor_in_source_path": bool(begin_anchor.get("anchor_in_source_path")),
        "end_anchor_in_source_path": bool(end_anchor.get("anchor_in_source_path")),
        "begin_time_match": bool(begin_time_match),
        "begin_price_match": bool(begin_price_match),
        "end_time_match": bool(end_time_match),
        "end_price_match": bool(end_price_match),
        "high_matches_source_range": bool(high_match),
        "low_matches_source_range": bool(low_match),
        "source_path_has_segments": bool(source_indices),
        "geometry_matches_anchors": bool(begin_time_match and begin_price_match and end_time_match and end_price_match),
        "range_matches_source_path": bool(high_match and low_match),
    }


def _build_segment_mapping(
    *,
    segment: Mapping[str, Any],
    group: Mapping[str, Any],
    source_by_idx: Mapping[int, Mapping[str, Any]],
    source_level: str,
    target_level: str,
    fallback_idx: int,
) -> dict[str, Any]:
    source_indices = _source_indices_from_group(group=group, source_by_idx=source_by_idx)
    src_range = _source_range(source_by_idx=source_by_idx, indices=source_indices)
    begin_anchor = _anchor_point(
        source_by_idx=source_by_idx,
        source_indices=source_indices,
        segment=segment,
        group=group,
        side_name="begin",
    )
    end_anchor = _anchor_point(
        source_by_idx=source_by_idx,
        source_indices=source_indices,
        segment=segment,
        group=group,
        side_name="end",
    )
    checks = _endpoint_checks(
        segment=segment,
        source_indices=source_indices,
        source_range=src_range,
        begin_anchor=begin_anchor,
        end_anchor=end_anchor,
    )
    idx = _segment_idx(segment, fallback=fallback_idx)
    return {
        "target_level": str(target_level).upper(),
        "target_segment_idx": int(idx),
        "target_display_name": f"{str(target_level).upper()}-{idx}",
        "mt5_segment_name": f"seg{int(fallback_idx) + 1}",
        "source_level": str(source_level).upper(),
        "source_group_label": str(segment.get("source_group_label") or group.get("label") or ""),
        "source_group_segment_count": _int(
            segment.get("source_group_segment_count"),
            _int(group.get("segment_count"), len(source_indices)),
        ),
        "source_segment_indices": [int(v) for v in source_indices],
        "source_begin_idx": int(source_indices[0]) if source_indices else None,
        "source_end_idx": int(source_indices[-1]) if source_indices else None,
        "target_geometry": {
            "t1": str(segment.get("t1") or ""),
            "p1": _round_price(segment.get("p1")),
            "t2": str(segment.get("t2") or ""),
            "p2": _round_price(segment.get("p2")),
            "high": _round_price(segment.get("high")),
            "low": _round_price(segment.get("low")),
            "dir": str(segment.get("dir") or ""),
            "is_sure": bool(segment.get("is_sure", True)),
        },
        "begin_anchor": begin_anchor,
        "end_anchor": end_anchor,
        "source_price_range": src_range,
        "endpoint_checks": checks,
    }


def _projection_port_stitch_events(refinement_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    events = refinement_payload.get("projection_port_stitch_events")
    if isinstance(events, list):
        return [dict(item) for item in events if isinstance(item, Mapping)]
    projection = refinement_payload.get("projection")
    if isinstance(projection, Mapping):
        events = projection.get("projection_port_stitch_events")
        if isinstance(events, list):
            return [dict(item) for item in events if isinstance(item, Mapping)]
    return []


def build_level_segment_provenance(
    *,
    target_level: str,
    source_level: str,
    final_segments: Sequence[Mapping[str, Any]],
    source_segments: Sequence[Mapping[str, Any]],
    refined_groups: Sequence[Mapping[str, Any]],
    refinement_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    source_by_idx = {_segment_idx(item, fallback=pos): dict(item) for pos, item in enumerate(source_segments)}
    groups = [dict(item) for item in refined_groups]
    mappings: list[dict[str, Any]] = []
    for pos, raw_segment in enumerate(final_segments):
        if pos >= len(groups):
            break
        mappings.append(
            _build_segment_mapping(
                segment=dict(raw_segment),
                group=groups[pos],
                source_by_idx=source_by_idx,
                source_level=source_level,
                target_level=target_level,
                fallback_idx=pos,
            )
        )

    mismatches = [
        item
        for item in mappings
        if not bool(item["endpoint_checks"]["geometry_matches_anchors"])
        or not bool(item["endpoint_checks"]["range_matches_source_path"])
        or not bool(item["endpoint_checks"]["begin_anchor_in_source_path"])
        or not bool(item["endpoint_checks"]["end_anchor_in_source_path"])
    ]
    return {
        "target_level": str(target_level).upper(),
        "source_level": str(source_level).upper(),
        "schema_version": "segment_provenance_v1",
        "target_segment_count": int(len(list(final_segments))),
        "source_segment_count": int(len(list(source_segments))),
        "mapping_count": int(len(mappings)),
        "group_count": int(len(groups)),
        "mismatch_count": int(len(mismatches)),
        "mismatches": [
            {
                "target_segment_idx": int(item["target_segment_idx"]),
                "source_group_label": str(item.get("source_group_label") or ""),
                "endpoint_checks": dict(item["endpoint_checks"]),
            }
            for item in mismatches
        ],
        "projection_port_stitch_events": _projection_port_stitch_events(refinement_payload or {}),
        "mappings": mappings,
    }


def build_pipeline_segment_provenance(payload: Mapping[str, Any]) -> dict[str, Any]:
    derived = dict(payload.get("_derived") or {})
    l0_segments = [dict(item) for item in list(derived.get("l0_segments") or [])]
    l1_projection = dict(payload.get("l1_projection") or {})
    l1_segments = [dict(item) for item in list(l1_projection.get("final_l1_segments") or [])]
    l2_projection = dict(payload.get("l2_projection") or {})
    l2_segments = [dict(item) for item in list(l2_projection.get("final_l2_segments") or [])]
    l1_refinement = dict(payload.get("stage2_refinement") or {})
    l2_refinement = dict(payload.get("l2_refinement") or {})

    l1_provenance = build_level_segment_provenance(
        target_level="L1",
        source_level="L0",
        final_segments=l1_segments,
        source_segments=l0_segments,
        refined_groups=list(l1_refinement.get("refined_groups_for_l1") or []),
        refinement_payload=l1_refinement,
    )
    l2_provenance = build_level_segment_provenance(
        target_level="L2",
        source_level="L1",
        final_segments=l2_segments,
        source_segments=l1_segments,
        refined_groups=list(l2_refinement.get("refined_groups_for_l1") or []),
        refinement_payload=l2_refinement,
    )
    expanded_l2_mappings: list[dict[str, Any]] = []
    l1_map_by_idx = {int(item["target_segment_idx"]): item for item in l1_provenance["mappings"]}
    for item in l2_provenance["mappings"]:
        expanded_l0_indices: list[int] = []
        for l1_idx in item.get("source_segment_indices") or []:
            l1_mapping = l1_map_by_idx.get(int(l1_idx))
            if l1_mapping is None:
                continue
            expanded_l0_indices.extend(int(v) for v in l1_mapping.get("source_segment_indices") or [])
        expanded_l2_mappings.append(
            {
                "target_l2_segment_idx": int(item["target_segment_idx"]),
                "source_l1_segment_indices": [int(v) for v in item.get("source_segment_indices") or []],
                "expanded_l0_segment_indices": sorted({int(v) for v in expanded_l0_indices}),
            }
        )
    return {
        "schema_version": "pipeline_segment_provenance_v1",
        "basis": "mt5_current_projection_geometry_with_source_group_mapping",
        "l1": l1_provenance,
        "l2": l2_provenance,
        "l2_expanded_to_l0": expanded_l2_mappings,
    }


__all__ = [
    "build_level_segment_provenance",
    "build_pipeline_segment_provenance",
]
