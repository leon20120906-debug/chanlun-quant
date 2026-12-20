"""One source-bound completion proof for both direct and multi-hop successors."""
from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

POLICY = "one_canonical_direct_or_rooted_successor_v1"


def build_successor_completion(
    rows: Sequence[Mapping[str, Any]],
    graph: Mapping[int, Sequence[Mapping[str, Any]]],
    candidate: Mapping[str, Any],
    rooted: Mapping[tuple[int, int], Mapping[str, Any]],
    direct: Mapping[tuple[int, int], Mapping[str, Any]],
    direct_eligible: frozenset[tuple[int, int]],
    natural_roots: Mapping[tuple[int, int], str],
    *,
    allowed: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None,
    terminal_is_extreme: Callable[[Mapping[str, Any]], bool],
) -> dict[str, Any] | None:
    start, end = int(candidate["start_offset"]), int(candidate["end_offset"])
    if any(r.get("is_sure") is False for r in rows[start:end + 1]):
        return None
    reverse_start = end + 1
    opposite = "down" if candidate["direction"] == "up" else "up"
    options = []
    for reverse in graph.get(reverse_start, ()):
        reverse_end = int(reverse["end_offset"])
        edge = (reverse_start, reverse_end + 1)
        if (reverse_end - reverse_start + 1 < 3
                or reverse.get("direction") != opposite
                or any(r.get("is_sure") is False for r in rows[reverse_start:reverse_end + 1])):
            continue
        reverse_range = [int(rows[reverse_start]["idx"]), int(rows[reverse_end]["idx"])]
        if allowed is not None and not allowed(candidate, {
            "confirmation_channel": "completed_successor_chain",
            "reverse_structure_range": reverse_range,
        }):
            continue
        child_options = []
        if edge in direct_eligible and direct.get(edge) is not None:
            child_options.append((0, "direct_strict_successor", direct[edge]))
        if rooted.get(edge) is not None:
            child_options.append((1, "rooted_successor_chain", rooted[edge]))
        for priority, kind, child in child_options:
            root_range = child.get("confirmation_root_range") or []
            if (len(root_range) != 2
                    or child.get("confirmation_root_natural_q0") is not True
                    or child.get("confirmation_root_terminal_is_directional_extreme") is not True
                    or int(root_range[0]) <= reverse_range[-1]
                    or int(child.get("confirmation_effective_seg_idx") or -1) != int(root_range[-1])
                    or tuple(root_range) not in natural_roots):
                continue
            options.append((int(root_range[-1]), priority, reverse_end,
                            int(reverse.get("segment_count") or 0), reverse, child, kind))
    if not options:
        return None
    _, _, _, _, reverse, child, kind = min(options, key=lambda item: item[:4])
    reverse_end = int(reverse["end_offset"])
    reverse_range = [int(rows[reverse_start]["idx"]), int(rows[reverse_end]["idx"])]
    root_range = [int(i) for i in child["confirmation_root_range"]]
    return {
        "policy": "opposite_same_level_acyclic_successor_completion_chain",
        "confirmation_channel": "completed_successor_chain",
        "successor_proof_policy": POLICY,
        "successor_proof_kind": kind,
        "direct_successor_eligibility_checked": kind == "direct_strict_successor",
        "completed_candidate_range": [int(rows[start]["idx"]), int(rows[end]["idx"])],
        "reverse_structure_range": reverse_range,
        "reverse_structure_segment_count": reverse_end - reverse_start + 1,
        "reverse_structure_direction": opposite,
        "reverse_structure_terminal_is_directional_extreme": bool(terminal_is_extreme(reverse)),
        "source_atoms_all_confirmed": True,
        "reverse_structure_requires_own_completion": True,
        "reverse_structure_completion_channel": str(child.get("confirmation_channel") or ""),
        "confirmation_root_range": root_range,
        "confirmation_root_direction": natural_roots[tuple(root_range)],
        "confirmation_root_natural_q0": True,
        "confirmation_root_terminal_is_directional_extreme": True,
        "completion_chain_steps": [
            {"range": reverse_range, "direction": opposite,
             "segment_count": reverse_end - reverse_start + 1, "role": "completed_immediate_successor"},
            {"range": root_range, "direction": natural_roots[tuple(root_range)],
             "segment_count": root_range[-1] - root_range[0] + 1, "role": "natural_q0_strict_terminal_root"},
        ],
        "nested_confirmation_depth": int(child.get("nested_confirmation_depth") or 0) + 1,
        "confirmation_effective_seg_idx": root_range[-1],
        "evidence_confirmation_asof_seg_idx": root_range[-1],
    }
