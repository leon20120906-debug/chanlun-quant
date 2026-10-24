"""Capture same-domain V9 root-L0 evidence for the soft-endpoint rule.

Each bounded domain is solved with the complete frozen 5727-segment source as
the third-BSP confirmation context.  This keeps the before/after candidate
domain and confirmation facts identical while allowing the production rule
module to change between captures.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from time import perf_counter
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "delivery/src"))

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION,
    _selected_third_bsp_protections,
    build_candidates,
    minimum_cover_path,
    normalize_source,
)
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision


CASES = (
    ("focus_1551_1565", 1551, 1565),
    ("start_only_1551_1559", 1551, 1559),
    ("start_only_1813_1821", 1813, 1821),
    ("start_only_2419_2429", 2419, 2429),
    ("start_only_2557_2569", 2557, 2569),
    ("start_only_3125_3135", 3125, 3135),
    ("start_only_3284_3292", 3284, 3292),
    ("start_only_3585_3593", 3585, 3593),
    ("start_only_4762_4770", 4762, 4770),
    ("selected_role_4149_guard", 4100, 4200),
    ("third_bsp_5300_5350_guard", 5300, 5350),
)


def _unit_from_candidate(
    candidate: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    unit_id: int,
) -> dict[str, Any]:
    role_payload = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    return {
        "final_unit_id": unit_id,
        "label": f"V9.evidence.{rows[0]['idx']}-{rows[-1]['idx']}",
        "unit_type": "walk",
        "source_layer": "ver9_whole_priority",
        "start_seg_idx": int(rows[0]["idx"]),
        "end_seg_idx": int(rows[-1]["idx"]),
        "segment_indices": [int(row["idx"]) for row in rows],
        "segment_count": len(rows),
        "direction": str(candidate["direction"]),
        "start_price": float(rows[0]["p1"]),
        "end_price": float(rows[-1]["p2"]),
        "source_stage1_trend_ids": [],
        "frozen": False,
        "is_sure": True,
        "partition_profile": RULE_VERSION,
        "partition_endpoint_status": str(candidate.get("partition_endpoint_status") or ""),
        "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
        "l0_whole_priority_role_facts": role_payload,
        "third_bsp_events": [dict(event) for event in candidate.get("third_bsp_events") or []],
        "third_bsp_boundary_violations": list(candidate.get("third_bsp_boundary_violations") or []),
        "hard_structure_violations": [],
    }


def _residual_unit(rows: Sequence[Mapping[str, Any]], *, unit_id: int) -> dict[str, Any]:
    return {
        "final_unit_id": unit_id,
        "label": f"V9.evidence.residual.{rows[0]['idx']}-{rows[-1]['idx']}",
        "unit_type": "residual",
        "source_layer": "ver9_residual",
        "start_seg_idx": int(rows[0]["idx"]),
        "end_seg_idx": int(rows[-1]["idx"]),
        "segment_indices": [int(row["idx"]) for row in rows],
        "segment_count": len(rows),
        "direction": "up" if float(rows[-1]["p2"]) > float(rows[0]["p1"]) else "down",
        "start_price": float(rows[0]["p1"]),
        "end_price": float(rows[-1]["p2"]),
        "frozen": False,
        "is_sure": False,
        "recursive_projection_blocked": True,
        "unresolved_reason": "bounded_evidence_no_legal_cover",
        "partition_profile": RULE_VERSION,
    }


def _capture_case(
    name: str,
    start_idx: int,
    end_idx: int,
    *,
    all_rows: Sequence[Mapping[str, Any]],
    third_bsp_context: L0ThirdBspContext,
) -> dict[str, Any]:
    started = perf_counter()
    domain = [dict(row) for row in all_rows if start_idx <= int(row["idx"]) <= end_idx]
    candidates, diagnostics = build_candidates(
        domain,
        endpoint_policy="legacy_compatible",
        third_bsp_context=third_bsp_context,
        apply_third_bsp_gate=True,
    )
    path = minimum_cover_path(len(domain), candidates, allow_unresolved=True)
    assert path is not None
    protections = _selected_third_bsp_protections(
        path,
        candidates,
        domain=domain,
        discovery_iteration=0,
    )
    selected_walk_end_offsets = {
        int(end) for _start, end, is_walk in path.edges if is_walk
    }
    for protection in protections:
        selected_offsets = sorted(
            selected_walk_end_offsets.intersection(
                int(value) for value in protection["allowed_end_offsets"]
            )
        )
        protection["selected_cut_after_global_idx"] = (
            int(domain[selected_offsets[0] - 1]["idx"]) if selected_offsets else None
        )
        protection["requirement_satisfied"] = bool(selected_offsets)

    units: list[dict[str, Any]] = []
    selected_roles: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for start, end, is_walk in path.edges:
        chunk = domain[start:end]
        if is_walk:
            candidate = next(
                candidate
                for candidate in candidates[start]
                if int(candidate["end_offset"]) + 1 == end
            )
            unit = _unit_from_candidate(candidate, chunk, unit_id=len(units))
            selected_roles.append(
                {
                    "range": [int(chunk[0]["idx"]), int(chunk[-1]["idx"])],
                    "endpoint_status": unit["partition_endpoint_status"],
                    "strict_endpoint_extreme_score": unit["strict_endpoint_extreme_score"],
                    "role_payload": unit["l0_whole_priority_role_facts"],
                }
            )
            events.extend(unit["third_bsp_events"])
        else:
            unit = _residual_unit(chunk, unit_id=len(units))
        units.append(unit)

    payload = {
        "base_level": "L0",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": list(all_rows),
        "final_units": units,
        "third_bsp_boundary_protections": protections,
    }
    audit = audit_final_same_level_walks(payload)
    return {
        "name": name,
        "domain": [start_idx, end_idx],
        "confirmation_context": [int(all_rows[0]["idx"]), int(all_rows[-1]["idx"])],
        "rows": domain,
        "partition": [
            {
                "start_seg_idx": int(unit["start_seg_idx"]),
                "end_seg_idx": int(unit["end_seg_idx"]),
                "unit_type": str(unit["unit_type"]),
                "direction": str(unit.get("direction") or ""),
            }
            for unit in units
        ],
        "selected_roles": selected_roles,
        "events": events,
        "cut_requirements": protections,
        "objective": {
            "unresolved_segments": path.unresolved_segment_count,
            "walk_count": path.walk_count,
            "endpoint_penalty": path.endpoint_penalty,
        },
        "candidate_diagnostics": diagnostics,
        "audit": audit,
        "elapsed_seconds": round(perf_counter() - started, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    fixture = ROOT / "delivery/tests/fixtures/ver9_xauusd_l0.json"
    all_rows = normalize_source(
        json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    )
    context = L0ThirdBspContext(all_rows)
    result = {
        "schema_version": "ver9_soft_endpoints_evidence_v1",
        "rule_version": RULE_VERSION,
        "algorithm_revision": sidepath_algorithm_revision(),
        "source": str(fixture.relative_to(ROOT)),
        "source_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "method": (
            "Exact bounded candidate graph and DP with the same complete 5727-segment "
            "third-BSP confirmation context for before and after captures."
        ),
        "cases": [
            _capture_case(
                name,
                start_idx,
                end_idx,
                all_rows=all_rows,
                third_bsp_context=context,
            )
            for name, start_idx, end_idx in CASES
        ],
    }
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "rule_version": RULE_VERSION,
        "algorithm_revision": result["algorithm_revision"],
        "cases": [
            {
                "name": case["name"],
                "partition": case["partition"],
                "objective": case["objective"],
                "audit_fail_count": case["audit"]["fail_count"],
                "elapsed_seconds": case["elapsed_seconds"],
            }
            for case in result["cases"]
        ],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
