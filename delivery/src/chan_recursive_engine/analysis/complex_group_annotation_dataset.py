from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .complex_group_annotation_learning import _load_relaxed_json, analyze_complex_group_annotations


def _build_sample_id(template_payload: Mapping[str, Any], manifest_payload: Mapping[str, Any]) -> str:
    source_meta = dict(manifest_payload.get("source_meta") or {})
    data_source = str(source_meta.get("data_source") or "unknown").lower()
    symbol = str(source_meta.get("symbol") or template_payload.get("symbol") or manifest_payload.get("symbol") or "unknown").lower()
    base_level = str(source_meta.get("base_level") or template_payload.get("base_level") or manifest_payload.get("base_level") or "unknown").lower()
    start_date = str(source_meta.get("start_date") or template_payload.get("sample_window") or "unknown").replace(" ", "").replace("to", "_").replace(":", "")
    end_date = str(source_meta.get("end_date_exclusive") or "unknown")
    return f"{data_source}_{symbol}_{base_level}_{start_date}_{end_date}".replace(".", "_")


def _build_dataset_entries(
    *,
    template_payload: Mapping[str, Any],
    learning_payload: Mapping[str, Any],
    manifest_payload: Mapping[str, Any],
) -> list[dict[str, Any]]:
    sample_id = _build_sample_id(template_payload, manifest_payload)
    source_meta = dict(manifest_payload.get("source_meta") or {})
    learning_by_label = {
        str(item.get("group_label")): dict(item)
        for item in list(learning_payload.get("groups") or [])
    }

    entries: list[dict[str, Any]] = []
    for raw_group in list(template_payload.get("groups") or []):
        label = str(raw_group.get("group_label") or "").strip()
        if not label:
            continue
        learned = learning_by_label.get(label, {})
        manual_blocks = [
            {
                "start_seg": int(item["start_seg"]),
                "end_seg": int(item["end_seg"]),
                "kind": str(item.get("kind") or "phase"),
                "length": int(item["end_seg"]) - int(item["start_seg"]) + 1,
            }
            for item in list(raw_group.get("manual_blocks") or [])
        ]
        entries.append(
            {
                "sample_id": sample_id,
                "group_key": f"{sample_id}:{label}",
                "group_label": label,
                "symbol": str(template_payload.get("symbol") or manifest_payload.get("symbol") or ""),
                "base_level": str(template_payload.get("base_level") or manifest_payload.get("base_level") or ""),
                "data_source": str(source_meta.get("data_source") or ""),
                "start_date": str(source_meta.get("start_date") or ""),
                "end_date_exclusive": str(source_meta.get("end_date_exclusive") or ""),
                "sample_window": str(template_payload.get("sample_window") or ""),
                "direction": str(raw_group.get("direction") or ""),
                "start_seg_idx": int(raw_group.get("start_seg_idx") or 0),
                "end_seg_idx": int(raw_group.get("end_seg_idx") or 0),
                "segment_count": int(raw_group.get("segment_count") or 0),
                "segment_indices": [int(value) for value in list(raw_group.get("segment_indices") or [])],
                "price_low": float(raw_group.get("price_low") or 0.0),
                "price_high": float(raw_group.get("price_high") or 0.0),
                "manual_blocks": manual_blocks,
                "manual_block_ranges": list(learned.get("manual_block_ranges") or []),
                "manual_block_lengths": list(learned.get("manual_block_lengths") or []),
                "split_decision": str(learned.get("split_decision") or ("split" if len(manual_blocks) > 1 else "no_split")),
                "overlap_center_count": int(learned.get("overlap_center_count") or 0),
                "overlap_center_lengths": list(learned.get("overlap_center_lengths") or []),
                "max_overlap_center_length": int(learned.get("max_overlap_center_length") or 0),
                "full_overlap_chain_length": int(learned.get("full_overlap_chain_length") or 0),
                "annotation_notes": str(raw_group.get("annotation_notes") or ""),
            }
        )
    return entries


def update_complex_group_annotation_dataset(
    *,
    annotation_template_path: Path,
    manifest_path: Path,
    dataset_path: Path,
) -> dict[str, Any]:
    template_payload = _load_relaxed_json(annotation_template_path)
    manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    learning_payload = analyze_complex_group_annotations(
        annotation_template_path=annotation_template_path,
        manifest_path=manifest_path,
    )

    incoming_entries = _build_dataset_entries(
        template_payload=template_payload,
        learning_payload=learning_payload,
        manifest_payload=manifest_payload,
    )

    if dataset_path.exists():
        dataset_payload = _load_relaxed_json(dataset_path)
    else:
        dataset_payload = {"dataset_version": 1, "entries": []}

    existing_entries = {
        str(item.get("group_key") or ""): dict(item)
        for item in list(dataset_payload.get("entries") or [])
        if str(item.get("group_key") or "")
    }
    for entry in incoming_entries:
        existing_entries[str(entry["group_key"])] = entry

    merged_entries = sorted(
        existing_entries.values(),
        key=lambda item: (
            str(item.get("sample_id") or ""),
            int(item.get("start_seg_idx") or 0),
            str(item.get("group_label") or ""),
        ),
    )

    split_entries = [item for item in merged_entries if str(item.get("split_decision")) == "split"]
    no_split_entries = [item for item in merged_entries if str(item.get("split_decision")) == "no_split"]

    split_phase_counts = [len(list(item.get("manual_blocks") or [])) for item in split_entries]
    summary = {
        "sample_count": len({str(item.get("sample_id") or "") for item in merged_entries}),
        "group_count": len(merged_entries),
        "split_group_count": len(split_entries),
        "no_split_group_count": len(no_split_entries),
        "phase_count_distribution": {
            str(count): sum(1 for item in split_entries if len(list(item.get("manual_blocks") or [])) == count)
            for count in sorted(set(split_phase_counts))
        },
        "symbols": sorted({str(item.get("symbol") or "") for item in merged_entries}),
    }

    return {
        "dataset_version": 1,
        "annotation_template_path": str(annotation_template_path),
        "manifest_path": str(manifest_path),
        "summary": summary,
        "entries": merged_entries,
    }


def render_complex_group_annotation_dataset_markdown(payload: Mapping[str, Any]) -> str:
    summary = dict(payload.get("summary") or {})
    lines: list[str] = []
    lines.append("# Complex Group Annotation Dataset")
    lines.append("")
    lines.append("## 结论")
    lines.append(
        f"- 当前样本库共收录 {int(summary.get('sample_count') or 0)} 个样本窗口、{int(summary.get('group_count') or 0)} 个复杂组标注。"
    )
    lines.append(
        f"- 其中 `split` 组 {int(summary.get('split_group_count') or 0)} 个，`no_split` 组 {int(summary.get('no_split_group_count') or 0)} 个。"
    )
    phase_distribution = ", ".join(
        f"{count}段={num}" for count, num in dict(summary.get("phase_count_distribution") or {}).items()
    ) or "-"
    lines.append(f"- 当前 `split` 组 phase 数分布：{phase_distribution}")
    lines.append("")
    lines.append("## 样本明细")
    lines.append("")
    lines.append("| sample_id | 组 | 决策 | phase blocks | 特征 |")
    lines.append("|---|---|---|---|---|")
    for item in list(payload.get("entries") or []):
        blocks = " | ".join(
            f"{block['start_seg']}-{block['end_seg']}"
            for block in list(item.get("manual_blocks") or [])
        )
        features = (
            f"seg={item.get('segment_count')}, "
            f"centers={item.get('overlap_center_count')}, "
            f"max_center={item.get('max_overlap_center_length')}, "
            f"full_chain={item.get('full_overlap_chain_length')}"
        )
        lines.append(
            f"| {item.get('sample_id')} | {item.get('group_label')} | {item.get('split_decision')} | {blocks or '-'} | {features} |"
        )
    lines.append("")
    lines.append("## 用途")
    lines.append("")
    lines.append("- 第一阶段：继续拟合 `split / no_split` 分类器。")
    lines.append("- 第二阶段：只对 `split` 组继续学习 phase 边界。")
    return "\n".join(lines) + "\n"
