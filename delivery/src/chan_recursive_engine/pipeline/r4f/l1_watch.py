"""Display-only overlap of V71 interpretations at one verified L1 frontier."""
from __future__ import annotations

from collections import Counter
from functools import lru_cache

from ..._release import R4F_RULE
from ..final_walk_audit import _v2_centers_from_selected_roles
from ..l0_movement_classifier import _l0_v2_hard_structure_violations
from ..provisional_extreme_observation import _legal_roles
from . import layers71, production, solve71, v71


def _identity(rows, center):
    return (rows[0]["idx"], rows[0]["direction"], tuple(center["core_segment_indices"]),
            tuple(center["segment_indices"]), tuple(center["extension_global_indices"]),
            center["zd"], center["zg"], center["dd"], center["gg"])


def _before_upgrade(rows, roles, failures, anchored_at):
    # A ninth member disqualifies its entire center. Only an independently
    # legal earlier batch can support a separate, unchanged preceding box.
    if failures != ["no_legal_role_interpretation", "center_segment_count_gte_9"]:
        return None
    centers = roles.get("centers", [])
    crowded = next((i for i, c in enumerate(centers)
                    if len(c["member_relative_offsets"]) >= 9), None)
    if not crowded:
        return None
    ninth = centers[crowded]["member_relative_offsets"][8]
    clock = rows[ninth]["seen_root"]
    cut = next(i for i, row in enumerate(rows) if row["seen_root"] == clock)
    prefix = rows[:cut]
    if len(prefix) < 4 or prefix[-1]["idx"] < anchored_at:
        return None
    prior, issues = _legal_roles(prefix, open_roles=True)
    if issues:
        return None

    def signature(c):
        return (c["core_relative_offsets"], c["member_relative_offsets"],
                c["extension_relative_offsets"], c["zd"], c["zg"])

    retained = []
    for old, current in zip(prior["centers"], centers[:crowded]):
        if signature(old) != signature(current):
            break
        retained.append(old)
    return (prefix, dict(prior, centers=retained)) if retained else None


def _branch_centers(graph, a, b, parent_idx, *, opened):
    rows = graph.r[a:b]
    if len(rows) < 4:
        return {}
    if opened:
        roles, failures = _legal_roles(rows, open_roles=True)
        if failures:
            # A fresh hypothetical cut cannot establish an earlier observation.
            if a != 0 or graph.pred is None:
                return {}
            earlier = _before_upgrade(rows, roles, failures, graph.pred["at"])
            if earlier is None:
                return {}
            rows, roles = earlier
    else:
        edge = graph.done.get((a, b)) or graph.candidates.get((a, b)) or graph.rawedges[a, b]
        roles = edge.get("_r4f_selected_roles") or graph.ctx.select_role_interpretation(
            rows, apply_bsp_gate=True, preserve_non_extreme_front_members=True,
        )
    indices = [r["idx"] for r in rows]
    unit = {"final_unit_id": parent_idx, "segment_indices": indices}
    if not opened and _l0_v2_hard_structure_violations(
        unit, segment_by_idx=graph.lookup, policy="ver9", role_payload=roles,
    ) != []:
        return {}
    parsed = _v2_centers_from_selected_roles(unit, indices=indices, rows=rows, role_payload=roles)
    if parsed is None:
        return {}
    return {_identity(rows, c): c for c in parsed[0] if 3 <= c["segment_count"] < 9}


def observe_pending_l1(payload, indices, source_by_idx, parent_idx, diagnostic):
    """Rebuild only the last graph. No new winner, cut, anchor or projection."""
    info = payload.get("r4f") or {}
    units = payload.get("final_units") or []
    raw = payload.get("segments") or []
    if (payload.get("rule_version") != R4F_RULE or payload.get("base_level") != "L1"
            or (payload.get("rules") or {}).get("engine") != R4F_RULE
            or info.get("status") != "complete" or info.get("tail_status") != "waiting"
            or not units or units[-1].get("unit_type") != "boundary_pending"
            or units[-1].get("segment_indices") != indices or len(indices) < 4
            or indices != list(range(indices[0], indices[-1] + 1))
            or info.get("read") != len(raw) or indices[-1] != len(raw)
            or info.get("frozen") != indices[0] - 1):
        return []
    diagnostic.update(status="partition_pending", start=indices[0], end=indices[-1],
                      parent_idx=parent_idx, path_count=0, common_count=0, disputed_count=0)
    keys = ("idx", "p1", "p2", "low", "high", "t1", "t2", "direction",
            "source_root_l0_segment_indices", "source_level_local_indices")
    if any(raw[i - 1].get("is_sure") is not True or source_by_idx[i].get("is_sure") is not True or
           any(raw[i - 1][key] != source_by_idx[i].get(key) for key in keys) for i in indices):
        return []
    edges = [u["r4f_edge"] for u in units if u["unit_type"] == "walk"]
    if not edges or edges[-1]["hi"] != indices[0] - 1:
        return []
    # If this batch committed a prefix, rebuild from its original domain,
    # retaining only paths which agree with every already committed edge.
    stop = len(raw)
    first = edges[-1]["source_domain"] if edges[-1]["at"] == stop else indices[0]
    committed = tuple(e["hi"] - first + 1 for e in edges if e["at"] == stop)
    proofs = production._digest([u["completion_confirmation_witness"] for u in units
                                 if u["unit_type"] == "walk" and u["r4f_edge"]["at"] == stop])
    pred = next((e for e in reversed(edges) if e["hi"] == first - 1), None)
    rows = v71.normalize(production._inputs(raw, 1)[first - 1:])
    if (not rows or not 1 <= first <= indices[0]
            or rows[indices[0] - first]["direction"] != units[-1]["direction"]
            or (committed and committed[-1] != indices[0] - first)):
        return []
    # The previous decision cannot split one physical confirmation batch.
    batch_ends = {rows[end - 1]["idx"] for end in layers71._batch_ends(rows)}
    if pred and pred["at"] >= first and pred["at"] not in batch_ends:
        return []
    graph = layers71._graph(rows, pred)
    paths = solve71.enumerate_paths(graph)
    if not paths:
        paths = solve71.blocked_center_exit_paths(graph, Counter())

    @lru_cache(None)
    def centers(a, b, opened):
        return _branch_centers(graph, a, b, parent_idx, opened=opened)

    common = None
    union = set()
    for path in paths:
        if path.ends[:len(committed)] != committed:
            continue
        if committed and production._digest(path.proofs[:len(committed)]) != proofs:
            continue
        diagnostic["path_count"] += 1
        branch = {}
        a = indices[0] - first
        for b in path.ends[len(committed):]:
            branch.update(centers(a, b, False))
            a = b
        branch.update(centers(a, len(rows), True))
        union.update(branch)
        common = branch if common is None else {k: c for k, c in common.items() if k in branch}
    common = common or {}
    diagnostic.update(common_count=len(common), disputed_count=len(union) - len(common))
    if common:
        diagnostic["status"] = "common_watch_only"
    result = []
    for key, center in sorted(common.items(), key=lambda pair: pair[1]["start_seg_idx"]):
        # The branches can disagree about the leave and the parent endpoint.
        # Only the box itself and the identical local origin are observable.
        result.append(dict(center, center_fact_source="r4f_common_watch_only",
                           watch_reason="r4f_common_watch_only", watch_only=True,
                           observation_origin_idx=key[0], observation_direction=key[1],
                           connector_global_indices=[], leave_global_indices=[]))
    return result
