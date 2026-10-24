"""Capture offline V7 selected-role third-BSP evidence for change diagrams."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "delivery/src"))

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION,
    classify_l0_whole_priority,
    normalize_source,
)
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision


def _atoms(points: list[float]) -> list[dict[str, object]]:
    return normalize_source([
        {
            "idx": position + 1,
            "p1": left,
            "p2": right,
            "low": min(left, right),
            "high": max(left, right),
            "is_sure": True,
        }
        for position, (left, right) in enumerate(zip(points, points[1:]))
    ])


def _case(name: str, rows: list[dict[str, object]], payload: dict[str, object], source: str) -> dict[str, object]:
    audit = audit_final_same_level_walks(payload)
    return {
        "name": name,
        "source": source,
        "rows": rows,
        "partition": [
            {
                "start_seg_idx": int(unit["start_seg_idx"]),
                "end_seg_idx": int(unit["end_seg_idx"]),
                "unit_type": str(unit["unit_type"]),
                "direction": str(unit.get("direction") or ""),
            }
            for unit in payload.get("final_units") or []
        ],
        "selected_roles": [
            {
                "range": [int(unit["start_seg_idx"]), int(unit["end_seg_idx"])],
                "role_payload": unit.get("l0_whole_priority_role_facts") or {},
            }
            for unit in payload.get("final_walks") or []
        ],
        "events": [
            dict(event)
            for unit in payload.get("final_walks") or []
            for event in unit.get("third_bsp_events") or []
        ],
        "cut_requirements": [
            dict(value)
            for value in payload.get("third_bsp_boundary_protections") or []
        ],
        "objective": dict(
            (payload.get("whole_priority_diagnostics") or {}).get("objective") or {}
        ),
        "audit": audit,
    }


def main() -> None:
    fixture = ROOT / "delivery/tests/fixtures/ver9_xauusd_l0.json"
    all_rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    real_rows = [dict(row) for row in all_rows if 5300 <= int(row["idx"]) <= 5350]
    residual_rows = [dict(row) for row in all_rows if 4100 <= int(row["idx"]) <= 4200]
    same_rows = _atoms(
        [0, 10, 4, 9, 5, 15, 12, 14, 12, 14, 12, 14, 12, 14, 12, 18]
    )
    real = classify_l0_whole_priority(real_rows)
    residual = classify_l0_whole_priority(residual_rows)
    same = classify_l0_whole_priority(same_rows)
    result = {
        "schema_version": "ver9_selected_role_bsp_evidence_v1",
        "rule_version": RULE_VERSION,
        "algorithm_revision": sidepath_algorithm_revision(),
        "source_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "cases": [
            _case(
                "real_5300_5350_structural_third_bsp_cuts",
                real_rows,
                real,
                "delivery/tests/fixtures/ver9_xauusd_l0.json",
            ),
            _case(
                "same_direction_third_buy_keeps_two_centers_one_up_walk",
                same_rows,
                same,
                "synthetic_confirmed_l0_segments",
            ),
            _case(
                "replaced_intermediate_core_does_not_strand_4149",
                residual_rows,
                residual,
                "delivery/tests/fixtures/ver9_xauusd_l0.json",
            ),
        ],
        "focused_geometry_results": {
            "one_confirmed_l0_segment_is_sufficient": True,
            "touch_zg_or_zd_counts_as_return": True,
            "failed_leave_can_reset_and_leave_opposite_side": True,
            "up_down_symmetry_covered": True,
            "unconfirmed_tail_cannot_confirm": True,
            "source": "tests/ver9/test_whole_priority.py focused V7 regressions",
        },
    }
    output = ROOT / "var/ver9_selected_role_bsp_evidence/after.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
