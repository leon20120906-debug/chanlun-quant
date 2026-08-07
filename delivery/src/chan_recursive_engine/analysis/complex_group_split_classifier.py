from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def classify_complex_group_split(group: Mapping[str, Any]) -> dict[str, Any]:
    label = str(group.get("group_label") or "")
    segment_count = _as_int(group.get("segment_count"))
    overlap_center_count = _as_int(group.get("overlap_center_count"))
    max_overlap_center_length = _as_int(group.get("max_overlap_center_length"))
    full_overlap_chain_length = _as_int(group.get("full_overlap_chain_length"))
    independent_overlap_pair_count = _as_int(group.get("independent_overlap_pair_count"))

    matched_rules: list[dict[str, Any]] = []

    # Rule S1:
    # A single very large internal center (>=9 seg) means the group itself
    # has already evolved beyond a normal single L0 movement and should be split.
    if max_overlap_center_length >= 9:
        matched_rules.append(
            {
                "rule_id": "S1_large_expanded_center",
                "reason": f"max_overlap_center_length={max_overlap_center_length} >= 9",
            }
        )

    # Rule S2:
    # Any two independent centers with full-range overlap are treated as
    # complex-center expansion and should be split.
    if overlap_center_count >= 2 and independent_overlap_pair_count >= 1:
        matched_rules.append(
            {
                "rule_id": "S2_any_two_center_overlap",
                "reason": (
                    f"overlap_center_count={overlap_center_count} >= 2 and "
                    f"independent_overlap_pair_count={independent_overlap_pair_count} >= 1"
                ),
            }
        )

    predicted_decision = "split" if matched_rules else "no_split"
    confidence = 0.55 if not matched_rules else min(0.65 + 0.1 * len(matched_rules), 0.95)

    return {
        "group_label": label,
        "predicted_decision": predicted_decision,
        "confidence": round(confidence, 2),
        "matched_rules": matched_rules,
        "features": {
            "segment_count": segment_count,
            "overlap_center_count": overlap_center_count,
            "max_overlap_center_length": max_overlap_center_length,
            "full_overlap_chain_length": full_overlap_chain_length,
            "independent_overlap_pair_count": independent_overlap_pair_count,
        },
    }


def analyze_complex_group_annotations(
    *,
    annotation_template_path: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    from .complex_group_annotation_learning import analyze_complex_group_annotations as _impl

    return _impl(
        annotation_template_path=annotation_template_path,
        manifest_path=manifest_path,
    )


def run_complex_group_split_classifier(
    *,
    annotation_template_path: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    learned = analyze_complex_group_annotations(
        annotation_template_path=annotation_template_path,
        manifest_path=manifest_path,
    )

    predictions: list[dict[str, Any]] = []
    correct = 0
    total = 0
    confusion = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}

    for group in list(learned.get("groups") or []):
        prediction = classify_complex_group_split(group)
        manual_decision = str(group.get("split_decision") or "no_split")
        predicted_decision = str(prediction["predicted_decision"])
        is_correct = manual_decision == predicted_decision
        total += 1
        if is_correct:
            correct += 1
        if manual_decision == "split" and predicted_decision == "split":
            confusion["tp"] += 1
        elif manual_decision == "no_split" and predicted_decision == "no_split":
            confusion["tn"] += 1
        elif manual_decision == "no_split" and predicted_decision == "split":
            confusion["fp"] += 1
        else:
            confusion["fn"] += 1

        predictions.append(
            {
                **prediction,
                "manual_decision": manual_decision,
                "is_correct": is_correct,
                "manual_block_ranges": list(group.get("manual_block_ranges") or []),
            }
        )

    accuracy = (correct / total) if total else 0.0

    return {
        "annotation_template_path": str(annotation_template_path),
        "manifest_path": str(manifest_path),
        "metrics": {
            "total_groups": total,
            "correct_predictions": correct,
            "accuracy": round(accuracy, 4),
            "confusion": confusion,
        },
        "rules": [
            {
                "rule_id": "S1_large_expanded_center",
                "description": "只要组内存在 >=9 段的大中枢，就先判为 split。",
            },
            {
                "rule_id": "S2_any_two_center_overlap",
                "description": "只要组内存在两个线段集合独立且 full range 重叠的中枢，就判为 split。",
            },
        ],
        "predictions": predictions,
    }


def render_complex_group_split_classifier_markdown(payload: Mapping[str, Any]) -> str:
    metrics = dict(payload.get("metrics") or {})
    confusion = dict(metrics.get("confusion") or {})
    lines: list[str] = []
    lines.append("# Complex Group Split / No-Split Classifier")
    lines.append("")
    lines.append("## 结论")
    lines.append(
        f"- 当前第一阶段分类器在人工标注的 {metrics.get('total_groups', 0)} 组样本上，"
        f"命中 {metrics.get('correct_predictions', 0)} 组，准确率 {metrics.get('accuracy', 0):.2%}。"
    )
    lines.append(
        f"- 混淆矩阵：TP={confusion.get('tp', 0)}, TN={confusion.get('tn', 0)}, "
        f"FP={confusion.get('fp', 0)}, FN={confusion.get('fn', 0)}。"
    )
    lines.append("- 这版分类器只做第一阶段 `split / no_split` 判定，不做 phase 边界细分。")
    lines.append("")
    lines.append("## 规则")
    lines.append("")
    for rule in list(payload.get("rules") or []):
        lines.append(f"- **{rule.get('rule_id')}**：{rule.get('description')}")
    lines.append("")
    lines.append("## 每组回放结果")
    lines.append("")
    lines.append("| 组 | 人工 | 预测 | 是否命中 | 特征 | 命中规则 |")
    lines.append("|---|---|---|---|---|---|")
    for item in list(payload.get("predictions") or []):
        features = dict(item.get("features") or {})
        feature_text = (
            f"span={features.get('segment_count')}, "
            f"centers={features.get('overlap_center_count')}, "
            f"max_center={features.get('max_overlap_center_length')}, "
            f"full_chain={features.get('full_overlap_chain_length')}"
        )
        rules = ",".join(str(r.get("rule_id")) for r in (item.get("matched_rules") or [])) or "-"
        hit = "yes" if item.get("is_correct") else "no"
        lines.append(
            f"| {item.get('group_label')} | {item.get('manual_decision')} | {item.get('predicted_decision')} | {hit} | {feature_text} | {rules} |"
        )
    lines.append("")
    lines.append("## 下一步")
    lines.append("")
    lines.append("- 如果这一步稳定，就只对预测为 `split` 的组继续做第二阶段 phase 边界切分。")
    return "\n".join(lines) + "\n"
