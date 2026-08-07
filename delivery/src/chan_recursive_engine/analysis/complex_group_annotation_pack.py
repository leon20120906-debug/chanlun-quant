from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ..pipeline.alternating_group_flow import run_alternating_group_flow_from_klines
from ..reporting.group_box_flow_html import render_group_box_flow_html
from .complex_group_annotation_learning import _load_review_candidates_from_manifest
from .complex_group_split_classifier import classify_complex_group_split


def _load_flow_context(manifest_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    input_snapshot = Path(str(manifest["files"]["input_snapshot"]))
    rows = json.loads(input_snapshot.read_text(encoding="utf-8"))
    payload = run_alternating_group_flow_from_klines(
        symbol=str(manifest["symbol"]),
        base_level=str(manifest["base_level"]),
        klines=rows,
        max_depth=int(manifest.get("max_depth") or 2),
        ab_min_run_len=int(manifest.get("ab_min_run_len") or 1),
        ab_confirm_opposite_len=int(manifest.get("ab_confirm_opposite_len") or 1),
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
    )
    segments = list((payload.get("_derived") or {}).get("l0_segments") or [])
    groups = list((payload.get("group_box_flow") or {}).get("groups_final") or [])
    return manifest, segments, groups


def build_complex_group_annotation_pack(*, manifest_path: Path) -> dict[str, Any]:
    manifest, segments, groups = _load_flow_context(manifest_path)
    review_by_label = _load_review_candidates_from_manifest(manifest_path)

    template_groups: list[dict[str, Any]] = []
    labelled_groups: list[dict[str, Any]] = []
    for group in groups:
        label = str(group.get("label") or "")
        review_item = review_by_label.get(label)
        if review_item is None:
            continue
        features = {
            "group_label": label,
            "segment_count": int(group.get("segment_count") or 0),
            "overlap_center_count": int(review_item.get("overlap_center_count") or 0),
            "max_overlap_center_length": max(
                [int(item.get("segment_count") or 0) for item in list(review_item.get("overlap_centers") or [])] or [0]
            ),
            "full_overlap_chain_length": int(review_item.get("full_overlap_chain_length") or 0),
        }
        prediction = classify_complex_group_split(features)
        predicted_decision = str(prediction.get("predicted_decision") or "no_split")
        suffix = "[S]" if predicted_decision == "split" else "[N]"
        labelled_groups.append({**group, "label": f"{label} {suffix}"})
        template_groups.append(
            {
                "group_label": label,
                "predicted_decision": predicted_decision,
                "predicted_rules": [str(item.get("rule_id") or "") for item in list(prediction.get("matched_rules") or [])],
                "direction": str(group.get("direction") or ""),
                "start_seg_idx": int(group.get("start_seg_idx") or 0),
                "end_seg_idx": int(group.get("end_seg_idx") or 0),
                "segment_count": int(group.get("segment_count") or 0),
                "segment_indices": [int(value) for value in list(group.get("segment_indices") or [])],
                "price_low": float(group.get("price_low") or 0.0),
                "price_high": float(group.get("price_high") or 0.0),
                "manual_blocks": [],
                "annotation_notes": "",
            }
        )

    source_meta = dict(manifest.get("source_meta") or {})
    annotation_template = {
        "symbol": str(manifest.get("symbol") or ""),
        "base_level": str(manifest.get("base_level") or ""),
        "sample_window": (
            f"{source_meta.get('start_date') or ''} to {source_meta.get('end_date_exclusive') or ''}".strip()
        ),
        "manifest_path": str(manifest_path),
        "instructions": {
            "fill_rule": "按全局 seg 编号填写 manual_blocks。每个 block 必须连续、不重叠，并尽量覆盖整个 group。",
            "kind_rule": "当前统一填写 phase。后续系统会从人工标注继续学习更细的走势规律。",
            "note_rule": "annotation_notes 可写平台换挡、极值、回抽完成、假突破失效等原因。",
        },
        "groups": template_groups,
    }

    title = f"{manifest.get('symbol')} {manifest.get('base_level')} complex-group annotation pack"
    subtitle = "只显示当前 review 候选复杂组；[S] = 当前第一阶段判为 split，[N] = 当前判为 no_split。在线段本体显示 seg 序号，便于人工标注。"
    html = render_group_box_flow_html(
        segments=segments,
        groups=labelled_groups,
        review_candidates=list(review_by_label.values()),
        title=title,
        subtitle=subtitle,
        show_seg_labels=True,
    )

    return {
        "manifest_path": str(manifest_path),
        "template": annotation_template,
        "html": html,
        "group_count": len(template_groups),
        "review_labels": [str(item["group_label"]) for item in template_groups],
    }
