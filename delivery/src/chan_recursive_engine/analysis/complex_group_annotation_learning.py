from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..pipeline.alternating_group_flow import run_alternating_group_flow_from_klines


@dataclass(frozen=True)
class ManualBlock:
    start_seg: int
    end_seg: int
    kind: str

    @property
    def length(self) -> int:
        return self.end_seg - self.start_seg + 1


@dataclass(frozen=True)
class LearnedGroupSummary:
    group_label: str
    direction: str
    start_seg_idx: int
    end_seg_idx: int
    segment_count: int
    manual_block_count: int
    manual_block_lengths: tuple[int, ...]
    manual_block_ranges: tuple[str, ...]
    split_decision: str
    overlap_center_count: int
    overlap_center_lengths: tuple[int, ...]
    max_overlap_center_length: int
    full_overlap_chain_length: int
    annotation_notes: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_label": self.group_label,
            "direction": self.direction,
            "start_seg_idx": self.start_seg_idx,
            "end_seg_idx": self.end_seg_idx,
            "segment_count": self.segment_count,
            "manual_block_count": self.manual_block_count,
            "manual_block_lengths": list(self.manual_block_lengths),
            "manual_block_ranges": list(self.manual_block_ranges),
            "split_decision": self.split_decision,
            "overlap_center_count": self.overlap_center_count,
            "overlap_center_lengths": list(self.overlap_center_lengths),
            "max_overlap_center_length": self.max_overlap_center_length,
            "full_overlap_chain_length": self.full_overlap_chain_length,
            "annotation_notes": self.annotation_notes,
        }


def _load_relaxed_json(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    fixed = re.sub(r",\s*,", ",", text)
    return json.loads(fixed)


def _center_core_indices(center: Mapping[str, Any]) -> tuple[int, ...]:
    raw = list(center.get("core_segment_indices") or [])
    if raw:
        return tuple(int(item) for item in raw)
    start_seg_idx = int(center.get("core_start_seg_idx") or center.get("start_seg_idx") or 0)
    end_seg_idx = int(center.get("core_end_seg_idx") or center.get("end_seg_idx") or start_seg_idx)
    return tuple(range(start_seg_idx, end_seg_idx + 1))


def _center_segment_indices(center: Mapping[str, Any]) -> tuple[int, ...]:
    raw = list(center.get("segment_indices") or center.get("evolution_segment_indices") or [])
    if raw:
        return tuple(int(item) for item in raw)
    return _center_core_indices(center)


def _centers_can_form_overlap_chain(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return set(_center_segment_indices(left)).isdisjoint(_center_segment_indices(right))


def _compute_full_overlap_chain_length(centers: list[Mapping[str, Any]]) -> tuple[int, list[float]]:
    full_overlap_chain_length = 1 if centers else 0
    running_chain_length = 1 if centers else 0
    adjacent_overlap_widths: list[float] = []
    for left, right in zip(centers, centers[1:]):
        if not _centers_can_form_overlap_chain(left, right):
            adjacent_overlap_widths.append(0.0)
            running_chain_length = 1
            continue
        overlap_low = max(float(left["full_low"]), float(right["full_low"]))
        overlap_high = min(float(left["full_high"]), float(right["full_high"]))
        overlap_width = max(0.0, overlap_high - overlap_low)
        adjacent_overlap_widths.append(overlap_width)
        if overlap_width > 0:
            running_chain_length += 1
            full_overlap_chain_length = max(full_overlap_chain_length, running_chain_length)
        else:
            running_chain_length = 1
    return full_overlap_chain_length, adjacent_overlap_widths


def _load_review_candidates_from_manifest(manifest_path: Path) -> dict[str, Mapping[str, Any]]:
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
    seg_by_idx = {
        int(item["idx"]): dict(item)
        for item in list((payload.get("_derived") or {}).get("l0_segments") or [])
    }
    review = (payload.get("group_box_flow") or {}).get("upgrade_review") or {}
    enriched: dict[str, Mapping[str, Any]] = {}
    for raw_item in (review.get("overlap_center_groups") or []):
        label = str(raw_item.get("label") or "").strip()
        if not label:
            continue
        item = dict(raw_item)
        centers = []
        for center in list(item.get("overlap_centers") or []):
            center_dict = dict(center)
            if "full_low" not in center_dict or "full_high" not in center_dict:
                covered_indices = [
                    int(idx)
                    for idx in list(
                        center_dict.get("evolution_segment_indices")
                        or center_dict.get("segment_indices")
                        or []
                    )
                    if int(idx) in seg_by_idx
                ]
                if not covered_indices:
                    start_seg_idx = int(
                        center_dict.get("evolution_start_seg_idx")
                        or center_dict.get("start_seg_idx")
                        or 0
                    )
                    end_seg_idx = int(
                        center_dict.get("evolution_end_seg_idx")
                        or center_dict.get("end_seg_idx")
                        or 0
                    )
                    covered_indices = [idx for idx in range(start_seg_idx, end_seg_idx + 1) if idx in seg_by_idx]
                covered = [seg_by_idx[idx] for idx in covered_indices]
                if covered:
                    center_dict["full_low"] = min(float(seg["low"]) for seg in covered)
                    center_dict["full_high"] = max(float(seg["high"]) for seg in covered)
                else:
                    center_dict["full_low"] = float(center_dict.get("center_low") or 0.0)
                    center_dict["full_high"] = float(center_dict.get("center_high") or 0.0)
            centers.append(center_dict)

        full_overlap_chain_length, adjacent_overlap_widths = _compute_full_overlap_chain_length(centers)

        item["overlap_centers"] = centers
        item["full_overlap_chain_length"] = full_overlap_chain_length
        item["adjacent_full_overlap_widths"] = adjacent_overlap_widths
        enriched[label] = item
    return enriched


def analyze_complex_group_annotations(
    *,
    annotation_template_path: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    annotation_payload = _load_relaxed_json(annotation_template_path)
    review_by_label = _load_review_candidates_from_manifest(manifest_path)

    group_summaries: list[LearnedGroupSummary] = []
    split_labels: list[str] = []
    no_split_labels: list[str] = []

    for raw_group in list(annotation_payload.get("groups") or []):
        label = str(raw_group.get("group_label") or "").strip()
        review_item = review_by_label.get(label, {})
        blocks = [
            ManualBlock(
                start_seg=int(item["start_seg"]),
                end_seg=int(item["end_seg"]),
                kind=str(item.get("kind") or "phase"),
            )
            for item in (raw_group.get("manual_blocks") or [])
        ]
        block_lengths = tuple(block.length for block in blocks)
        split_decision = "split" if len(blocks) > 1 else "no_split"
        if split_decision == "split":
            split_labels.append(label)
        else:
            no_split_labels.append(label)
        center_lengths = tuple(int(c.get("segment_count") or 0) for c in (review_item.get("overlap_centers") or []))
        summary = LearnedGroupSummary(
            group_label=label,
            direction=str(raw_group.get("direction") or ""),
            start_seg_idx=int(raw_group.get("start_seg_idx") or 0),
            end_seg_idx=int(raw_group.get("end_seg_idx") or 0),
            segment_count=int(raw_group.get("segment_count") or 0),
            manual_block_count=len(blocks),
            manual_block_lengths=block_lengths,
            manual_block_ranges=tuple(f"{block.start_seg}-{block.end_seg}" for block in blocks),
            split_decision=split_decision,
            overlap_center_count=len(center_lengths),
            overlap_center_lengths=center_lengths,
            max_overlap_center_length=max(center_lengths) if center_lengths else 0,
            full_overlap_chain_length=int(review_item.get("full_overlap_chain_length") or 0),
            annotation_notes=str(raw_group.get("annotation_notes") or ""),
        )
        group_summaries.append(summary)

    candidate_rules = [
        {
            "rule_id": "R1",
            "description": "先做 split / no_split 判定，再做 phase 边界切分；不要把 3~5 段中枢直接当最终输出块。",
            "evidence_groups": split_labels + no_split_labels,
        },
        {
            "rule_id": "R2",
            "description": "如果组内只是普通下上下/上上下推进，且没有形成中枢扩张或更高一级复杂结构，则整组保留为一个 L0 走势。",
            "evidence_groups": no_split_labels,
        },
        {
            "rule_id": "R3",
            "description": "如果组内出现中枢扩张、上下中枢价格重叠或明显平台换挡，则复杂组拆成多个 phase，最终输出块数通常为 3~5 段。",
            "evidence_groups": split_labels,
        },
        {
            "rule_id": "R4",
            "description": "3~5 段中枢只是内部观测单元，最终 phase block 可明显长于 5 根 seg。",
            "evidence_groups": [summary.group_label for summary in group_summaries if any(length > 5 for length in summary.manual_block_lengths)],
        },
    ]

    aggregate = {
        "group_count": len(group_summaries),
        "split_group_count": len(split_labels),
        "no_split_group_count": len(no_split_labels),
        "split_labels": split_labels,
        "no_split_labels": no_split_labels,
        "max_overlap_center_length_by_group": {
            summary.group_label: summary.max_overlap_center_length for summary in group_summaries
        },
    }

    return {
        "annotation_template_path": str(annotation_template_path),
        "manifest_path": str(manifest_path),
        "aggregate": aggregate,
        "groups": [summary.to_dict() for summary in group_summaries],
        "candidate_rules": candidate_rules,
    }


def render_learning_summary_markdown(payload: Mapping[str, Any]) -> str:
    lines: list[str] = []
    aggregate = dict(payload.get("aggregate") or {})
    lines.append("# Complex Group Annotation Learning Summary")
    lines.append("")
    lines.append("## 结论")
    lines.append(
        f"- 标注组数：{aggregate.get('group_count', 0)}；"
        f"SPLIT：{aggregate.get('split_group_count', 0)}；"
        f"NO_SPLIT：{aggregate.get('no_split_group_count', 0)}。"
    )
    lines.append("- 当前最稳定的框架是：先做 `split / no_split` 判定，再对 `split` 组做 phase 边界切分。")
    lines.append("- `3~5` 段中枢更像内部观测单元，不应直接作为最终 L0 输出块。")
    lines.append("")
    lines.append("## 每组人工标注摘要")
    lines.append("")
    lines.append("| 组 | 决策 | 手工分段 | 中枢长度 | 备注 |")
    lines.append("|---|---|---|---|---|")
    for group in list(payload.get("groups") or []):
        block_text = " / ".join(str(x) for x in (group.get("manual_block_ranges") or []))
        center_text = ",".join(str(x) for x in (group.get("overlap_center_lengths") or []))
        note = str(group.get("annotation_notes") or "").replace("\n", " ").strip()
        lines.append(
            f"| {group['group_label']} | {group['split_decision']} | {block_text or '-'} | {center_text or '-'} | {note or '-'} |"
        )
    lines.append("")
    lines.append("## 第一轮归纳规则")
    lines.append("")
    for rule in list(payload.get("candidate_rules") or []):
        evidence = ", ".join(rule.get("evidence_groups") or [])
        lines.append(f"- **{rule.get('rule_id')}**：{rule.get('description')}（样本：{evidence}）")
    lines.append("")
    lines.append("## 下一步建议")
    lines.append("")
    lines.append("- 先实现第一阶段 `split / no_split` 分类器，只要求贴近这 10 组标注。")
    lines.append("- 第二阶段边界切分暂时只在 `split` 组上做，避免把整套流程再次做碎。")
    return "\n".join(lines) + "\n"
