"""MT5-only boxes from the verified, still-revisable V71 parent suffix.

The original bundle, including watch centers consumed by BSP, is read-only.
This projection is published separately, bound to a successful generation.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from chan_recursive_engine._release import R4F_RULE
from chan_recursive_engine.pipeline.provisional_extreme_observation import _legal_roles
from chan_recursive_engine.pipeline.publication_transaction import _sha256_file, _sha256_json
from chan_recursive_engine.pipeline.r4f import layers71, production, solve71, v71
from chan_recursive_engine.pipeline.r4f.l1_watch import _branch_centers

from .minute_feed import _atomic_json
from .naming import build_symbol_level_stub

SCHEMA = "chan_forming_centers_v1"


def _require(check, reason):
    if not check:
        raise ValueError(reason)


def _selected_tail(rows, edges, expected_state, level):
    """Use the saved decision cursor, never arbitrary preview pivots."""
    offset = rows[0]["idx"] - 1
    start = edges[-1]["hi"] if edges else offset
    stop = rows[-1]["idx"]
    make_graph = layers71._graph if level else v71.Graph
    end_batches = layers71._batch_ends(rows) if level else range(1, len(rows) + 1)
    end_batches = [offset + i for i in end_batches]
    _require(not edges or edges[-1]["at"] in end_batches, "partial_confirmation_batch")

    def verified(graph, begin, path, skip=0):
        cuts = path.ends[skip:]
        evidence = path.proofs[skip:]
        _require(len(cuts) == len(evidence), "missing_cut_evidence")
        left = begin
        for right, proof in zip(cuts, evidence):
            _require(left < right < len(graph.r), "invalid_path")
            v71._unit(graph.r, left, right, stop, proof)
            left = right
        return graph, begin, cuts
    if edges and edges[-1]["at"] == stop:
        # This same clock has already locked part of a path. Match both
        # the immutable prefix and the remaining selection saved by V71.
        first = edges[-1]["source_domain"] - 1
        pred = next((e for e in reversed(edges) if e["hi"] == first), None)
        _require(offset <= first <= start, "changed_source_domain")
        graph = make_graph(rows[first-offset:], pred)
        paths = solve71.enumerate_paths(graph)
        if level and not paths:
            paths = solve71.blocked_center_exit_paths(graph, Counter())
        locked = [e for e in edges if e["at"] == stop]
        prefix = tuple(e["hi"] - first for e in locked)
        cuts = prefix + tuple(start - first + v for v in edges[-1]["prior_after"])
        proofs = production._digest([e["proof"] for e in locked])
        matches = [path for path in paths if path.ends == cuts
                   and production._digest(path.proofs[:len(prefix)]) == proofs]
        _require(edges[-1]["state_after"] == expected_state and matches, "changed_committed_path")
        return verified(graph, start - first, matches[0], len(prefix))

    # No later batch has a committed cut. Reuse the actual solver and
    # guard in physical confirmation order; reject any cursor disagreement.
    pred = edges[-1] if edges else None
    prior = tuple(pred["prior_after"]) if pred else ()
    graph = winner = None
    anchored = False
    state = "initial"
    for end in end_batches:
        if pred and end <= pred["at"]:
            continue
        if not pred and (level or not anchored):
            head = (layers71._head if level else v71._head)(rows[:end-offset]) if end-offset >= 3 else None
            if head is None:
                continue
            anchored = True
            head += offset
            if head != start:
                prior = ()
                start = head
        if end - start < 2:
            continue
        graph = make_graph(rows[start-offset:end-offset], pred)
        counts = Counter()
        moves, winner, state = solve71.decide(graph, prior, counts)
        if moves:
            guarded, _ = v71._guard(graph, winner, moves, end, counts)
            _require(not guarded, "unexpected_new_cut")
            state = "waiting"
        if winner is not None:
            prior = tuple(winner.ends)
    _require(graph is not None and graph.r[-1]["idx"] == stop and winner is not None
             and state == expected_state, "unverified_selection")
    return verified(graph, 0, winner)


def _boxes(entry, level, existing):
    payload = entry["payload"]
    name = f"L{level}"
    _require(payload["base_level"] == name and payload["rule_version"] == R4F_RULE
             and payload["rules"]["engine"] == R4F_RULE
             and payload["rules"]["endpoint_policy"] == "legacy_compatible", "wrong_rules")
    units = payload["final_units"]
    if not units or units[-1]["unit_type"] != "boundary_pending":
        return []
    tail = units[-1]
    ids = tail["segment_indices"]
    if len(ids) < 4:
        return []
    source = production._inputs(payload["segments"], level)
    rows = v71.normalize(source)
    if not rows or rows[-1]["idx"] - ids[0] + 1 < 4:
        return []
    audit = payload["fallback_repair"]["after_audit"]
    edges = production._verified_edges(
        dict(payload, audit=audit, formal_next_segments=entry["formal_next_segments"]), source, level,
    )
    info = payload["r4f"]
    _require(info["status"] == "complete" and info["read"] == rows[-1]["idx"]
             and info["tail_status"] == tail["r4f_tail_status"]
             and info["tail_status"] in {"waiting", "forming", "commit"}
             and tail["boundary_pending_side"] in {"suffix", "both"}
             and tail["is_sure"] is False and tail["recursive_projection_blocked"] is True
             and (not level or tail["source_atoms_all_confirmed"] is True)
             and ids == list(range(ids[0], len(source) + 1))
             and (not edges or ids[0] == edges[-1]["hi"] + 1), "invalid_tail")
    graph, start, cuts = _selected_tail(rows, edges, info["tail_status"], level)
    _require(graph.r[start]["idx"] == ids[0] and graph.r[start]["direction"] == tail["direction"],
             "changed_parent_origin")
    # Never resurrect a center invalidated by nine members, even if a
    # competing pending split could make an earlier subsection look legal.
    _, failure = _legal_roles(graph.r[start:], open_roles=True)
    if "center_segment_count_gte_9" in failure:
        return []
    used = [(c["start_seg_idx"], c["end_seg_idx"]) for c in existing]
    out = []
    for end in (*cuts, len(graph.r)):
        _require(start < end <= len(graph.r), "invalid_pending_partition")
        opened = end == len(graph.r)
        if opened and not level and "center_segment_count_gte_9" in _legal_roles(
            graph.r[start:end], open_roles=True,
        )[1]:
            break
        selected = _branch_centers(graph, start, end, tail["final_unit_id"], opened=opened)
        for center in selected.values():
            a, b = center["start_seg_idx"], center["end_seg_idx"]
            members = center["segment_indices"]
            core = center["core_segment_indices"]
            _require(ids[0] <= a <= b <= ids[-1] and members == list(range(a, b + 1))
                     and 3 <= len(members) < 9 and core == members[:3]
                     and center["zd"] < center["zg"], "invalid_member_roles")
            if any(a <= right and left <= b for left, right in used):
                continue
            used.append((a, b))
            out.append(dict(
                level=name, start_seg_idx=a, end_seg_idx=b, segment_count=len(members),
                start_time=str(source[a - 1]["t1"]).replace("-", ".").replace("T", " "),
                end_time=str(source[b - 1]["t2"]).replace("-", ".").replace("T", " "),
                zd=center["zd"], zg=center["zg"], origin_idx=graph.r[start]["idx"],
                as_of_root=production._clock(rows[-1]),
                kind="provisional" if cuts or info["tail_status"] == "waiting" else "forming",
                watch_only=True, is_sure=False, eligible_for_leave_based_bsp=False,
            ))
        start = end
    return out


def _binding(path, receipt, scope):
    matches = [b for b in receipt["required_files"] if b["scope"] == scope and b["name"] == path.name]
    _require(len(matches) == 1 and matches[0]["generation"] == receipt["generation"], "unbound_source")
    return matches[0]


def _bound(path, receipt, scope):
    binding = _binding(path, receipt, scope)
    data = path.read_bytes()
    _require(len(data) == binding["size"]
             and "sha256:" + hashlib.sha256(data).hexdigest() == binding["sha256"], "source_changed")
    return json.loads(data)


def publish_symbol(symbol, output_dir, mt5_dir, algorithm):
    stub = build_symbol_level_stub(symbol, "1M")
    audit_dir = Path(output_dir) / stub / "sidepath_audit"
    receipt_path = audit_dir.parent / f"{stub}_L0_to_L4_publication_receipt.json"
    path = Path(mt5_dir) / f"{stub}_forming_centers.json"
    gen_path = Path(mt5_dir) / f"{stub}_generation.json"
    receipt = json.loads(receipt_path.read_bytes())
    self_rev = receipt.pop("self_revision")
    _require(receipt["schema_version"] == "sidepath_publication_receipt_v2"
             and receipt["stub"] == stub and _sha256_json(receipt) == self_rev, "invalid_receipt")
    gen = _bound(gen_path, receipt, "mt5")
    _require(gen["schema_version"] == "sidepath_mt5_generation_v1"
             and gen["revision"] == receipt["generation"] and gen["symbol"] == symbol
             and gen["manifest_revision"] == receipt["manifest_revision"]
             and gen["base_level"] == "1M", "wrong_generation")
    manifest = _bound(audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json", receipt, "audit")
    _require(manifest["algorithm_revision"] == algorithm and manifest["output_scope"] == "mt5_l2"
             and manifest["symbol"] == symbol, "unmatched_algorithm")
    result = dict(schema=SCHEMA, symbol=symbol, base_level="1M", receipt_digest=self_rev,
                  producer_digest=_sha256_file(Path(__file__)),
                  source_generation_revision=gen["revision"], display_only=True, execution_allowed=False)
    try:
        previous = json.loads(path.read_bytes())
    except (OSError, ValueError):
        previous = None
    # An unchanged, previously published projection needs no solver replay.
    # Verify all source bytes against the same receipt even on a cache hit.
    reuse = (isinstance(previous, dict) and all(previous.get(k) == v for k, v in result.items())
             and previous.get("revision") == _sha256_json({k: v for k, v in previous.items() if k != "revision"})
             and isinstance(previous.get("boxes"), list) and previous.get("count") == len(previous["boxes"]))
    boxes = []
    for level in (1, 2, 0):
        name = f"L{level}"
        centers = _bound(Path(mt5_dir) / f"{stub}_{name}_centers.json", receipt, "mt5")
        _require(centers["revision"] == gen["center_level_revisions"][name], "wrong_center_revision")
        source_path = audit_dir / f"{stub}_{name}_sidepath.json"
        if reuse:
            binding = _binding(source_path, receipt, "audit")
            _require(source_path.stat().st_size == binding["size"]
                     and _sha256_file(source_path) == binding["sha256"], "source_changed")
            continue
        data = _bound(source_path, receipt, "audit")
        proof = data["authoritative_chain_evidence"]
        _require(proof["revision"] == manifest["analysis_chain_evidence_revisions"][name]
                 and proof["entry"]["payload"]["symbol"] == symbol, "wrong_evidence")
        boxes.extend(_boxes(proof["entry"], level, centers["centers"] + centers["preview_centers"]))
        del data, proof
    _require(_bound(gen_path, receipt, "mt5") == gen
             and json.loads(receipt_path.read_bytes())["self_revision"] == self_rev, "generation_changed")
    if reuse:
        return previous["count"]
    result.update(count=len(boxes), boxes=boxes)
    result["revision"] = _sha256_json(result)
    if previous != result:
        _atomic_json(path, result)
    return len(boxes)


def publish_forming_centers(results, output_dir, mt5_dir, algorithm):
    """A failed diagnostic must never block a committed sync or its alerts."""
    report = {}
    for row in results:
        if row.get("status") != "ok" or row.get("base_level") != "1M":
            continue
        symbol = row["symbol"]
        try:
            count = publish_symbol(symbol, output_dir, mt5_dir, algorithm)
            report[symbol] = {"status": "ok", "count": count}
        except Exception as exc:
            report[symbol] = {"status": "unavailable", "reason": type(exc).__name__ + ": " + str(exc)[:160]}
            # Do not leave a valid-looking supplement after a failed source check.
            stale = Path(mt5_dir) / (build_symbol_level_stub(symbol, "1M") + "_forming_centers.json")
            if stale.is_file():
                try:
                    _atomic_json(stale, {"schema": SCHEMA, "status": "unavailable", "boxes": []})
                except OSError:
                    report[symbol]["clear_failed"] = True
    return report
