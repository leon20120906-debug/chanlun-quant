"""Capture the real adjacent V5 third-BSP boundary conflict offline."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "delivery/src"))

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION,
    classify_l0_whole_priority,
)
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision


BASELINE_REVISION = "sha256:e1980614a0b3114f103f0e989ddfafd75a9e3f07dfd92e7d17ca4023fddd9be5"


def _load_v4_classifier():
    path = (
        ROOT
        / "var/ver9_third_bsp_baseline/delivery/src/chan_recursive_engine/pipeline"
        / "l0_whole_priority.py"
    )
    spec = importlib.util.spec_from_file_location(
        "chan_recursive_engine.pipeline._third_bsp_v4_l0_whole_priority",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("V4 baseline module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _partition(payload):
    return [
        {
            "start_seg_idx": int(row["start_seg_idx"]),
            "end_seg_idx": int(row["end_seg_idx"]),
            "unit_type": str(row["unit_type"]),
            "direction": str(row.get("direction") or ""),
        }
        for row in payload.get("final_units") or []
    ]


def _roles(payload):
    return [
        {
            "range": [int(row["start_seg_idx"]), int(row["end_seg_idx"])],
            "role_payload": row.get("l0_whole_priority_role_facts") or {},
        }
        for row in payload.get("final_walks") or []
    ]


def _diagnostic_events(payload, rows):
    context = L0ThirdBspContext(rows)
    events = []
    for row in payload.get("final_walks") or []:
        indices = [int(value) for value in row.get("segment_indices") or []]
        selected = [source for source in rows if int(source["idx"]) in set(indices)]
        events.extend(
            context.events_for_role_payload(
                candidate_rows=selected,
                role_payload=row.get("l0_whole_priority_role_facts") or {},
            )
        )
    return events


def _write(path: Path, *, payload, rows, rule_version, revision, baseline=False):
    audit_payload = dict(payload)
    audit_payload["base_level"] = "L0"
    audit = audit_final_same_level_walks(audit_payload)
    protections = [
        dict(row) for row in payload.get("third_bsp_boundary_protections") or []
    ]
    active_events = [dict(row["event"]) for row in protections]
    result = {
        "schema_version": "ver9_third_bsp_conflict_evidence_v1",
        "rule_version": str(rule_version),
        "algorithm_revision": str(revision),
        "status": (
            "v4_before_rule"
            if baseline
            else "not_deliverable_adjacent_required_boundaries_leave_one_segment"
        ),
        "cases": [
            {
                "name": "real_5300_5350_adjacent_A_5325_5326_conflict",
                "source": "delivery/tests/fixtures/ver9_xauusd_l0.json",
                "source_sha256": hashlib.sha256(
                    (ROOT / "delivery/tests/fixtures/ver9_xauusd_l0.json").read_bytes()
                ).hexdigest(),
                "rows": rows,
                "partition": _partition(payload),
                "selected_roles": _roles(payload),
                "events": active_events,
                "diagnostic_events_if_v5_geometry_applied": (
                    _diagnostic_events(payload, rows) if baseline else active_events
                ),
                "boundary_protections": protections,
                "objective": dict(
                    (payload.get("whole_priority_diagnostics") or {}).get("objective")
                    or {}
                ),
                "audit": audit,
            }
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    fixture = ROOT / "delivery/tests/fixtures/ver9_xauusd_l0.json"
    all_rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    rows = [dict(row) for row in all_rows if 5300 <= int(row["idx"]) <= 5350]
    v4_module = _load_v4_classifier()
    before = v4_module.classify_l0_whole_priority(rows)
    after = classify_l0_whole_priority(rows)
    output = ROOT / "var/ver9_third_bsp_conflict"
    _write(
        output / "before.json",
        payload=before,
        rows=rows,
        rule_version=v4_module.RULE_VERSION,
        revision=BASELINE_REVISION,
        baseline=True,
    )
    _write(
        output / "after.json",
        payload=after,
        rows=rows,
        rule_version=RULE_VERSION,
        revision=sidepath_algorithm_revision(),
    )
    print(output / "before.json")
    print(output / "after.json")


if __name__ == "__main__":
    main()
