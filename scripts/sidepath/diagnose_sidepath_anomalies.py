from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Produce a read-only diagnostic bundle even when production gates reject it."""


import argparse
import json
from pathlib import Path

from _paths import add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_delivery import build_l0_to_l4_delivery  # noqa: E402
from chan_recursive_engine.pipeline.final_walk_audit import (  # noqa: E402
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    rows = json.loads(args.input.read_text(encoding="utf-8"))["segments"]
    bundle = build_l0_to_l4_delivery(rows, symbol=args.symbol, base_level=args.base_level)
    severe = [row for row in bundle.get("anomalies") or [] if row.get("severity") == "severe"]
    level_summaries = []
    detailed_failures: list[dict] = []
    detailed_pending: list[dict] = []
    analysis_levels = (bundle.get("analysis_report") or {}).get("levels") or []
    for analysis_level in analysis_levels:
        payload = analysis_level.get("payload") or {}
        level = str(analysis_level.get("level") or "")
        final_units = [dict(row) for row in payload.get("final_units") or []]
        audit = audit_final_same_level_walks(
            {"base_level": level, "segments": payload.get("segments") or [], "final_units": payload.get("final_units") or []}
        )
        for unit in audit.get("failed_units") or []:
            severity = classify_final_walk_issue_severity(
                unit,
                input_segment_count=int(analysis_level.get("input_segment_count") or 0),
            )
            if severity == "severe":
                unit_id = int(unit.get("final_unit_id", -1))
                pos = next((i for i, row in enumerate(final_units) if int(row.get("final_unit_id", -2)) == unit_id), -1)
                context = []
                if pos >= 0:
                    for row in final_units[max(0, pos - 3) : pos + 4]:
                        context.append(
                            {
                                "final_unit_id": row.get("final_unit_id"),
                                "start_seg_idx": row.get("start_seg_idx"),
                                "end_seg_idx": row.get("end_seg_idx"),
                                "segment_count": row.get("segment_count"),
                                "direction": row.get("direction"),
                                "source_layer": row.get("source_layer"),
                                "source_final_unit_ids": row.get("source_final_unit_ids"),
                                "source_stage1_trend_ids": row.get("source_stage1_trend_ids"),
                            }
                        )
                related_repairs = [
                    row
                    for row in ((payload.get("fallback_repair") or {}).get("repairs") or [])
                    if unit_id == int(row.get("source_final_unit_id", -999))
                    or [int(unit.get("start_seg_idx", -1)), int(unit.get("end_seg_idx", -1))]
                    in (row.get("source_ranges") or [])
                ]
                detailed_failures.append(
                    {
                        "level": level,
                        "severity": severity,
                        "unit_context": context,
                        "related_repairs": related_repairs,
                        "nearby_segments": [
                            {
                                key: row.get(key)
                                for key in ("idx", "p1", "p2", "high", "low", "dir", "direction")
                            }
                            for row in payload.get("segments") or []
                            if int(unit.get("start_seg_idx", -1)) - 12
                            <= int(row.get("idx", -999))
                            <= int(unit.get("end_seg_idx", -1)) + 15
                        ],
                        **unit,
                    }
                )
        for unit in audit.get("unit_audits") or []:
            if str(unit.get("status") or "") != "pending":
                continue
            unit_id = int(unit.get("final_unit_id", -1))
            pos = next((i for i, row in enumerate(final_units) if int(row.get("final_unit_id", -2)) == unit_id), -1)
            context = []
            if pos >= 0:
                for row in final_units[max(0, pos - 3) : pos + 4]:
                    context.append(
                        {
                            "final_unit_id": row.get("final_unit_id"),
                            "unit_type": row.get("unit_type"),
                            "start_seg_idx": row.get("start_seg_idx"),
                            "end_seg_idx": row.get("end_seg_idx"),
                            "segment_count": row.get("segment_count"),
                            "direction": row.get("direction"),
                            "source_layer": row.get("source_layer"),
                        }
                    )
            detailed_pending.append({"level": level, "unit_context": context, **unit})
    for run in (bundle.get("manifest") or {}).get("level_runs") or []:
        level_summaries.append(
            {
                "level": run.get("level"),
                "input_segment_count": run.get("input_segment_count"),
                "output_segment_count": run.get("output_segment_count"),
                "validation": run.get("validation"),
                "fallback_before": run.get("fallback_before"),
                "fallback_after": run.get("fallback_after"),
            }
        )
    report = {
        "schema_version": "sidepath_anomaly_diagnostic_v1",
        "symbol": args.symbol,
        "input_path": str(args.input),
        "input_segment_count": len(rows),
        "quality_gate": (bundle.get("manifest") or {}).get("quality_gate") or {},
        "severe_anomaly_count": len(severe),
        "severe_anomalies": severe,
        "detailed_severe_failures": detailed_failures,
        "detailed_pending_units": detailed_pending,
        "level_summaries": level_summaries,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"symbol": args.symbol, "severe_anomaly_count": len(severe), "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
