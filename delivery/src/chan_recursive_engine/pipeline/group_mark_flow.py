from __future__ import annotations

import json
from typing import Any, Literal

Direction = Literal["up", "down"]


def segment_direction(segment: dict[str, Any]) -> Direction:
    direction = str(segment.get("dir") or "").strip().upper()
    if direction == "UP":
        return "up"
    if direction == "DOWN":
        return "down"
    return "up" if float(segment["p2"]) >= float(segment["p1"]) else "down"


def opposite_direction(direction: Direction) -> Direction:
    return "down" if direction == "up" else "up"


def build_alternating_cycle_chains(
    l0_segments: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted(l0_segments, key=lambda item: int(item["idx"]))
    if not ordered:
        return [], []

    current_dir: Direction = segment_direction(ordered[0])
    cursor = int(ordered[0]["idx"])
    max_idx = int(ordered[-1]["idx"])

    up_chains: list[dict[str, Any]] = []
    down_chains: list[dict[str, Any]] = []
    next_chain_id = {"up": 0, "down": 0}

    while cursor <= max_idx:
        candidates = [
            seg
            for seg in ordered
            if int(seg["idx"]) >= cursor and segment_direction(seg) == current_dir
        ]
        if not candidates:
            other = opposite_direction(current_dir)
            has_other = any(
                int(seg["idx"]) >= cursor and segment_direction(seg) == other for seg in ordered
            )
            if has_other:
                current_dir = other
                continue
            break

        picked: list[dict[str, Any]] = [candidates[0]]
        prev = candidates[0]
        pos = 1
        while pos < len(candidates):
            nxt = candidates[pos]
            if current_dir == "up":
                if float(nxt["high"]) > float(prev["high"]):
                    picked.append(nxt)
                    prev = nxt
                    pos += 1
                    continue

                recovery_pos: int | None = None
                for lookahead_pos in range(pos, min(pos + 3, len(candidates))):
                    probe = candidates[lookahead_pos]
                    prev_idx = int(prev["idx"])
                    probe_idx = int(probe["idx"])
                    opposite_segments = [
                        seg
                        for seg in ordered
                        if prev_idx < int(seg["idx"]) < probe_idx and segment_direction(seg) == "down"
                    ]
                    opposite_chain_confirmed = len(opposite_segments) >= 2 and any(
                        float(opposite_segments[idx]["low"]) < float(opposite_segments[idx - 1]["low"])
                        for idx in range(1, len(opposite_segments))
                    )
                    if opposite_chain_confirmed:
                        break
                    if float(probe["high"]) > float(prev["high"]):
                        recovery_pos = int(lookahead_pos)
                        break
                if recovery_pos is None:
                    break

                recovered = candidates[recovery_pos]
                picked.append(recovered)
                prev = recovered
                pos = recovery_pos + 1
                continue

            if float(nxt["low"]) < float(prev["low"]):
                picked.append(nxt)
                prev = nxt
                pos += 1
                continue

            recovery_pos = None
            for lookahead_pos in range(pos, min(pos + 3, len(candidates))):
                probe = candidates[lookahead_pos]
                prev_idx = int(prev["idx"])
                probe_idx = int(probe["idx"])
                opposite_segments = [
                    seg
                    for seg in ordered
                    if prev_idx < int(seg["idx"]) < probe_idx and segment_direction(seg) == "up"
                ]
                opposite_chain_confirmed = len(opposite_segments) >= 2 and any(
                    float(opposite_segments[idx]["high"]) > float(opposite_segments[idx - 1]["high"])
                    for idx in range(1, len(opposite_segments))
                )
                if opposite_chain_confirmed:
                    break
                if float(probe["low"]) < float(prev["low"]):
                    recovery_pos = int(lookahead_pos)
                    break
            if recovery_pos is None:
                break

            recovered = candidates[recovery_pos]
            picked.append(recovered)
            prev = recovered
            pos = recovery_pos + 1

        chain = {
            "chain_id": int(next_chain_id[current_dir]),
            "direction": current_dir,
            "start_seg_idx": int(picked[0]["idx"]),
            "end_seg_idx": int(picked[-1]["idx"]),
            "segment_indices": [int(v["idx"]) for v in picked],
            "high_sequence": [float(v["high"]) for v in picked],
            "low_sequence": [float(v["low"]) for v in picked],
            "segment_count": len(picked),
            "rule": (
                "alternating_up_high_keep_rising_until_fail"
                if current_dir == "up"
                else "alternating_down_low_keep_falling_until_fail"
            ),
        }
        if current_dir == "up":
            up_chains.append(chain)
        else:
            down_chains.append(chain)
        next_chain_id[current_dir] += 1

        cursor = int(picked[-1]["idx"]) + 1
        current_dir = opposite_direction(current_dir)

    return up_chains, down_chains


def flatten_runs_by_time(
    up_chains: list[dict[str, Any]],
    down_chains: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for chain in up_chains:
        runs.append(
            {
                "direction": "up",
                "segment_indices": [int(v) for v in chain["segment_indices"]],
                "start_seg_idx": int(chain["start_seg_idx"]),
                "end_seg_idx": int(chain["end_seg_idx"]),
                "segment_count": int(chain["segment_count"]),
            }
        )
    for chain in down_chains:
        runs.append(
            {
                "direction": "down",
                "segment_indices": [int(v) for v in chain["segment_indices"]],
                "start_seg_idx": int(chain["start_seg_idx"]),
                "end_seg_idx": int(chain["end_seg_idx"]),
                "segment_count": int(chain["segment_count"]),
            }
        )
    return sorted(runs, key=lambda item: int(item["start_seg_idx"]))


def apply_ab_confirmation(
    raw_runs: list[dict[str, Any]],
    *,
    min_run_len: int,
    confirm_opposite_len: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not raw_runs:
        return [], []

    threshold = max(int(min_run_len), int(confirm_opposite_len), 1)
    confirmed = [json.loads(json.dumps(raw_runs[0]))]
    suppressed: list[dict[str, Any]] = []

    for run in raw_runs[1:]:
        last = confirmed[-1]
        if str(run["direction"]) == str(last["direction"]):
            merged_idx = list(last["segment_indices"]) + list(run["segment_indices"])
            last["segment_indices"] = sorted({int(v) for v in merged_idx})
            last["start_seg_idx"] = int(min(int(last["start_seg_idx"]), int(run["start_seg_idx"])))
            last["end_seg_idx"] = int(max(int(last["end_seg_idx"]), int(run["end_seg_idx"])))
            last["segment_count"] = int(len(last["segment_indices"]))
            continue

        if int(run["segment_count"]) >= threshold:
            confirmed.append(json.loads(json.dumps(run)))
        else:
            suppressed.append(json.loads(json.dumps(run)))

    compact: list[dict[str, Any]] = []
    for run in confirmed:
        if compact and str(compact[-1]["direction"]) == str(run["direction"]):
            merged_idx = list(compact[-1]["segment_indices"]) + list(run["segment_indices"])
            compact[-1]["segment_indices"] = sorted({int(v) for v in merged_idx})
            compact[-1]["start_seg_idx"] = int(min(int(compact[-1]["start_seg_idx"]), int(run["start_seg_idx"])))
            compact[-1]["end_seg_idx"] = int(max(int(compact[-1]["end_seg_idx"]), int(run["end_seg_idx"])))
            compact[-1]["segment_count"] = int(len(compact[-1]["segment_indices"]))
            continue
        compact.append(run)

    return compact, suppressed


def rebuild_direction_chains_from_runs(
    l0_segments: list[dict[str, Any]],
    runs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    idx_map = {int(seg["idx"]): seg for seg in l0_segments}
    next_chain_id = {"up": 0, "down": 0}
    up_chains: list[dict[str, Any]] = []
    down_chains: list[dict[str, Any]] = []

    for run in sorted(runs, key=lambda item: int(item["start_seg_idx"])):
        direction: Direction = str(run["direction"]).strip().lower()  # type: ignore[assignment]
        seg_indices = sorted(int(v) for v in run["segment_indices"])
        segs = [idx_map[idx] for idx in seg_indices if idx in idx_map]
        if not segs:
            continue

        chain = {
            "chain_id": int(next_chain_id[direction]),
            "direction": direction,
            "start_seg_idx": int(seg_indices[0]),
            "end_seg_idx": int(seg_indices[-1]),
            "segment_indices": seg_indices,
            "high_sequence": [float(seg["high"]) for seg in segs],
            "low_sequence": [float(seg["low"]) for seg in segs],
            "segment_count": len(seg_indices),
            "rule": (
                "alternating_ab_up_confirmed"
                if direction == "up"
                else "alternating_ab_down_confirmed"
            ),
        }
        if direction == "up":
            up_chains.append(chain)
        else:
            down_chains.append(chain)
        next_chain_id[direction] += 1

    return up_chains, down_chains


def build_chain_sequence(
    up_chains: list[dict[str, Any]],
    down_chains: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for chain in up_chains:
        merged.append(
            {
                "direction": "up",
                "chain_id": int(chain["chain_id"]),
                "start_seg_idx": int(chain["start_seg_idx"]),
                "end_seg_idx": int(chain["end_seg_idx"]),
                "segment_count": int(chain["segment_count"]),
                "segment_indices": [int(v) for v in chain["segment_indices"]],
            }
        )
    for chain in down_chains:
        merged.append(
            {
                "direction": "down",
                "chain_id": int(chain["chain_id"]),
                "start_seg_idx": int(chain["start_seg_idx"]),
                "end_seg_idx": int(chain["end_seg_idx"]),
                "segment_count": int(chain["segment_count"]),
                "segment_indices": [int(v) for v in chain["segment_indices"]],
            }
        )
    return sorted(merged, key=lambda item: (int(item["start_seg_idx"]), int(item["end_seg_idx"])))


def absorb_singleton_pair_into_next_in_sequence(
    chain_sequence: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not chain_sequence:
        return [], []

    ordered = sorted(chain_sequence, key=lambda item: (int(item["start_seg_idx"]), int(item["end_seg_idx"])))
    absorbed_sequence: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []

    pos = 0
    while pos < len(ordered):
        if (
            pos + 1 < len(ordered)
            and int(ordered[pos]["segment_count"]) == 1
            and int(ordered[pos + 1]["segment_count"]) == 1
        ):
            left = ordered[pos]
            right = ordered[pos + 1]
            pair_indices = sorted(
                {
                    *(int(v) for v in left["segment_indices"]),
                    *(int(v) for v in right["segment_indices"]),
                }
            )
            if pos + 2 < len(ordered):
                nxt = ordered[pos + 2]
                merged_indices = sorted({*pair_indices, *(int(v) for v in nxt["segment_indices"])})
                merged_item = dict(nxt)
                merged_item["segment_indices"] = merged_indices
                merged_item["start_seg_idx"] = int(min(merged_indices))
                merged_item["end_seg_idx"] = int(max(merged_indices))
                merged_item["segment_count"] = int(len(merged_indices))
                merged_item["rule"] = "global_singleton_pair_absorbed_into_next_group"
                absorbed_sequence.append(merged_item)
                events.append(
                    {
                        "pair_id": int(len(events)),
                        "left_direction": str(left["direction"]),
                        "right_direction": str(right["direction"]),
                        "next_direction": str(nxt["direction"]),
                        "left_chain_id": int(left["chain_id"]),
                        "right_chain_id": int(right["chain_id"]),
                        "next_chain_id": int(nxt["chain_id"]),
                        "left_seg_idx": int(pair_indices[0]),
                        "right_seg_idx": int(pair_indices[-1]),
                        "pair_segment_indices": pair_indices,
                        "merged_segment_indices": merged_indices,
                        "segment_indices": merged_indices,
                        "start_seg_idx": int(min(merged_indices)),
                        "end_seg_idx": int(max(merged_indices)),
                        "rule": "global_singleton_pair_absorbed_into_next_group",
                    }
                )
                pos += 3
                continue

            merged_item = {
                "direction": str(right["direction"]),
                "chain_id": int(right["chain_id"]),
                "start_seg_idx": int(min(pair_indices)),
                "end_seg_idx": int(max(pair_indices)),
                "segment_count": int(len(pair_indices)),
                "segment_indices": pair_indices,
                "rule": "global_singleton_pair_merged_without_next_group",
            }
            absorbed_sequence.append(merged_item)
            events.append(
                {
                    "pair_id": int(len(events)),
                    "left_direction": str(left["direction"]),
                    "right_direction": str(right["direction"]),
                    "next_direction": None,
                    "left_chain_id": int(left["chain_id"]),
                    "right_chain_id": int(right["chain_id"]),
                    "next_chain_id": None,
                    "left_seg_idx": int(pair_indices[0]),
                    "right_seg_idx": int(pair_indices[-1]),
                    "pair_segment_indices": pair_indices,
                    "merged_segment_indices": pair_indices,
                    "segment_indices": pair_indices,
                    "start_seg_idx": int(min(pair_indices)),
                    "end_seg_idx": int(max(pair_indices)),
                    "rule": "global_singleton_pair_merged_without_next_group",
                }
            )
            pos += 2
            continue

        absorbed_sequence.append(dict(ordered[pos]))
        pos += 1

    for gid, item in enumerate(absorbed_sequence):
        item["global_group_id"] = int(gid)

    return absorbed_sequence, events


def connect_group_gaps_in_sequence(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    connected: list[dict[str, Any]] = []
    ordered = sorted(groups, key=lambda item: (int(item["start_seg_idx"]), int(item["end_seg_idx"])))
    for gid, item in enumerate(ordered, 1):
        original_indices = sorted({int(v) for v in item.get("segment_indices", [])})
        if len(original_indices) <= 1:
            new_indices = list(original_indices)
        else:
            start_idx = int(min(original_indices))
            end_idx = int(max(original_indices))
            new_indices = list(range(start_idx, end_idx + 1))
        if not new_indices:
            continue
        connected_item = dict(item)
        connected_item["group_id"] = int(gid)
        connected_item["original_segment_indices"] = original_indices
        connected_item["segment_indices"] = new_indices
        connected_item["segment_count"] = int(len(new_indices))
        connected_item["start_seg_idx"] = int(new_indices[0])
        connected_item["end_seg_idx"] = int(new_indices[-1])
        connected_item["connected_from_sparse"] = bool(len(new_indices) > len(original_indices))
        connected_item["rule"] = (
            "connected_group_range_fill"
            if connected_item["connected_from_sparse"]
            else "singleton_group_keep_original"
        )
        connected.append(connected_item)
    return connected


def build_render_marks_from_groups(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    marks: list[dict[str, Any]] = []
    for item in groups:
        mark_id = int(item.get("group_id", item.get("global_group_id", 0)))
        marks.append(
            {
                "pair_id": mark_id - 1,
                "label": f"G{mark_id}",
                "left_direction": str(item.get("direction") or ""),
                "right_direction": str(item.get("direction") or ""),
                "left_chain_id": int(item.get("chain_id", -1)),
                "right_chain_id": int(item.get("chain_id", -1)),
                "left_seg_idx": int(item["start_seg_idx"]),
                "right_seg_idx": int(item["end_seg_idx"]),
                "start_seg_idx": int(item["start_seg_idx"]),
                "end_seg_idx": int(item["end_seg_idx"]),
                "segment_indices": [int(v) for v in item.get("segment_indices", [])],
                "next_direction": None,
                "next_chain_id": None,
                "rule": str(item.get("rule") or "group_mark"),
            }
        )
    return marks


def build_group_mark_preview_payload(
    *,
    l0_segments: list[dict[str, Any]],
    ab_min_run_len: int,
    ab_confirm_opposite_len: int,
    connect_group_gaps: bool,
    mark_connected_groups: bool,
) -> dict[str, Any]:
    up_raw = [item for item in l0_segments if segment_direction(item) == "up"]
    down_raw = [item for item in l0_segments if segment_direction(item) == "down"]

    alt_up_chains_raw, alt_down_chains_raw = build_alternating_cycle_chains(l0_segments)
    alt_runs_raw = flatten_runs_by_time(alt_up_chains_raw, alt_down_chains_raw)
    alt_runs_confirmed, alt_suppressed_runs = apply_ab_confirmation(
        alt_runs_raw,
        min_run_len=max(int(ab_min_run_len), 1),
        confirm_opposite_len=max(int(ab_confirm_opposite_len), 1),
    )
    up_chains, down_chains = rebuild_direction_chains_from_runs(l0_segments, alt_runs_confirmed)
    up_kept, up_removed = list(up_raw), []
    down_kept, down_removed = list(down_raw), []

    up_kept_idx = {int(item["idx"]) for item in up_kept}
    down_kept_idx = {int(item["idx"]) for item in down_kept}
    up_qualified_idx = sorted({int(idx) for chain in up_chains for idx in chain["segment_indices"]})
    down_qualified_idx = sorted({int(idx) for chain in down_chains for idx in chain["segment_indices"]})
    chain_sequence_before = build_chain_sequence(up_chains, down_chains)
    chain_sequence_after, singleton_pairs = absorb_singleton_pair_into_next_in_sequence(chain_sequence_before)
    connected_groups = connect_group_gaps_in_sequence(chain_sequence_after) if bool(connect_group_gaps) else []
    render_marks = (
        build_render_marks_from_groups(connected_groups)
        if bool(mark_connected_groups) and connected_groups
        else singleton_pairs
    )

    return {
        "containment_disabled": True,
        "expansion_rule": "alternating",
        "group_direction": "both",
        "connect_group_gaps": bool(connect_group_gaps),
        "mark_connected_groups": bool(mark_connected_groups),
        "ab_suppressed_run_count": len(alt_suppressed_runs),
        "alternating_start_direction": (segment_direction(l0_segments[0]) if l0_segments else None),
        "l0_segment_count": len(l0_segments),
        "singleton_pair_absorb_count": len(singleton_pairs),
        "connected_group_count": len(connected_groups),
        "up": {
            "raw_segment_count": len(up_raw),
            "kept_segment_count_after_containment_merge": len(up_kept),
            "removed_segment_count_by_containment": len(up_removed),
            "chain_count": len(up_chains),
            "qualified_segment_count": len(up_qualified_idx),
            "qualified_segment_indices": up_qualified_idx,
            "kept_segment_indices": sorted(int(item["idx"]) for item in up_kept),
            "removed_segments": up_removed,
            "chains": up_chains,
        },
        "down": {
            "raw_segment_count": len(down_raw),
            "kept_segment_count_after_containment_merge": len(down_kept),
            "removed_segment_count_by_containment": len(down_removed),
            "chain_count": len(down_chains),
            "qualified_segment_count": len(down_qualified_idx),
            "qualified_segment_indices": down_qualified_idx,
            "kept_segment_indices": sorted(int(item["idx"]) for item in down_kept),
            "removed_segments": down_removed,
            "chains": down_chains,
        },
        "ab_suppressed_runs": alt_suppressed_runs,
        "global_chain_sequence_before": chain_sequence_before,
        "global_chain_sequence_after": chain_sequence_after,
        "singleton_pair_absorb_events": singleton_pairs,
        "global_connected_groups": connected_groups,
        "groups": connected_groups,
        "render_marks": render_marks,
        "_derived": {
            "up_kept_idx": up_kept_idx,
            "down_kept_idx": down_kept_idx,
            "up_kept": up_kept,
            "down_kept": down_kept,
            "up_removed": up_removed,
            "down_removed": down_removed,
            "up_chains": up_chains,
            "down_chains": down_chains,
            "singleton_pairs": singleton_pairs,
        },
    }


__all__ = [
    "segment_direction",
    "build_group_mark_preview_payload",
]
