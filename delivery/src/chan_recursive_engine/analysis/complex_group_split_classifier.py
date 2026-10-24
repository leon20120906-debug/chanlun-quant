from __future__ import annotations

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

