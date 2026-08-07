from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Validate recursive same-level L0→L4 output on complete engine L0 exports."""


import json
import sys
import time
from pathlib import Path


from _paths import REPO_ROOT as ROOT, add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_recursive  # noqa: E402
from chan_recursive_engine.pipeline.final_walk_audit import (  # noqa: E402
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)


SYNC_ROOT = ROOT / "rust_core" / "artifacts" / "mt5_sync"
OUT = ROOT / "artifacts" / "l0_trend_visualization" / "same_level_recursive_full_input_validation.json"
DATASETS = (
    ("EURUSD_KL_TYPE_K_1M", "EURUSD_KL_TYPE_K_1M_L0_full.json"),
    ("NZDUSD_KL_TYPE_K_1M", "NZDUSD_KL_TYPE_K_1M_L0_full.json"),
)


def _validate(symbol: str, file_name: str) -> dict:
    path = SYNC_ROOT / symbol / file_name
    source = json.loads(path.read_text(encoding="utf-8"))["segments"]
    started = time.perf_counter()
    report = classify_same_level_recursive(source, symbol=symbol, max_level=4)
    elapsed = time.perf_counter() - started
    levels: list[dict] = []
    passed = True
    for row in report["levels"]:
        validation = row["validation"]
        audit = audit_final_same_level_walks(
            {
                "base_level": row["level"],
                "segments": row["payload"].get("segments") or [],
                "final_units": row["payload"].get("final_units") or [],
            }
        )
        middle_failures = [
            unit
            for unit in audit.get("failed_units") or []
            if classify_final_walk_issue_severity(
                unit,
                input_segment_count=int(row["input_segment_count"]),
            ) == "severe"
        ]
        level_passed = bool(
            validation["no_internal_residual"]
            and validation["no_even_confirmed_unit"]
            and validation["no_same_direction_adjacent_walk"]
            and validation["l1_projection_sequence_valid"]
            and validation["projected_count_matches_final_walks"]
            and validation["projected_direction_matches_source_walk"]
            and validation["only_edge_nonprojectable_walks"]
            and not middle_failures
        )
        passed = passed and level_passed
        levels.append(
            {
                "level": row["level"],
                "input_segment_count": row["input_segment_count"],
                "output_segment_count": row["output_segment_count"],
                "boundary_pending_count": validation["boundary_pending_count"],
                "final_residual_count": validation["final_residual_count"],
                "passed": level_passed,
                "middle_severe_anomaly_count": len(middle_failures),
            }
        )
    return {
        "symbol": symbol,
        "input_path": str(path),
        "root_l0_segment_count": len(source),
        "elapsed_seconds": round(elapsed, 3),
        "highest_materialized_level": report["highest_materialized_level"],
        "levels": levels,
        "passed": passed,
    }


def main() -> None:
    datasets = [_validate(symbol, file_name) for symbol, file_name in DATASETS]
    output = {
        "schema_version": "same_level_recursive_full_input_validation_v1",
        "requested_max_level": 4,
        "datasets": datasets,
        "all_passed": all(row["passed"] for row in datasets),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in datasets:
        counts = ", ".join(f"{level['level']}:{level['input_segment_count']}→{level['output_segment_count']}" for level in row["levels"])
        print(f"{row['symbol']}: {counts}; elapsed={row['elapsed_seconds']}s; passed={row['passed']}")
    print(f"report={OUT}")
    if not output["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
