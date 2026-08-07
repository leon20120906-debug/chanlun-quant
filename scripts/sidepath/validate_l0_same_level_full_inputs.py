from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Validate the side-path L0→L1 rule flow on complete engine L0 exports.

This is deliberately separate from the fast 500/2000 pytest samples.  It
checks that direct Rust-engine L0-full schema can pass through the same Python
rule flow without internal residuals, even blocks, same-direction adjacent
walks, or fabricated L1 gaps.  Prefix/suffix ``boundary_pending`` is allowed:
it is an explicit open-input marker and is intentionally excluded from L1.
"""


import json
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402
add_project_paths()
sys.path.insert(0, str(ENGINE))

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks  # noqa: E402


DATASETS = (
    ("EURUSD_KL_TYPE_K_1M", "EURUSD_KL_TYPE_K_1M_L0_full.json"),
    ("NZDUSD_KL_TYPE_K_1M", "NZDUSD_KL_TYPE_K_1M_L0_full.json"),
)
SYNC_ROOT = ROOT / "rust_core" / "artifacts" / "mt5_sync"
OUT = ROOT / "artifacts" / "l0_trend_visualization" / "l0_same_level_full_input_validation.json"


def _validate(symbol: str, file_name: str) -> dict:
    path = SYNC_ROOT / symbol / file_name
    rows = json.loads(path.read_text(encoding="utf-8"))["segments"]
    started = time.perf_counter()
    payload = classify_l0_same_level_walks(rows)
    elapsed_seconds = time.perf_counter() - started
    validation = payload["validation"]
    l1_validation = payload["l1_confirmation"]["validation"]
    result = {
        "symbol": symbol,
        "input_path": str(path),
        "segment_count": len(rows),
        "elapsed_seconds": round(elapsed_seconds, 3),
        "final_walk_count": validation["final_walk_count"],
        "final_residual_count": validation["final_residual_count"],
        "boundary_pending_count": validation["final_boundary_pending_count"],
        "same_direction_adjacent_pair_count": len(validation["same_direction_adjacent_pairs"]),
        "even_unit_count": len(validation["even_unit_ids"]),
        "confirmed_l1_count": payload["l1_confirmation"]["confirmed_l1_count"],
        "unconfirmed_final_unit_count": payload["l1_confirmation"]["unconfirmed_final_unit_count"],
        "l1_sequence_valid": l1_validation["is_valid_confirmed_l1_sequence"],
        "unexpected_l1_gap_count": len(l1_validation["confirmed_unexpected_uncovered_l0_segment_indices"]),
    }
    result["passed"] = bool(
        validation["is_valid_full_cover"]
        and validation["final_residual_count"] == 0
        and not validation["even_unit_ids"]
        and not validation["same_direction_adjacent_pairs"]
        and l1_validation["is_valid_confirmed_l1_sequence"]
        and not l1_validation["confirmed_unexpected_uncovered_l0_segment_indices"]
    )
    return result


def main() -> None:
    results = [_validate(symbol, file_name) for symbol, file_name in DATASETS]
    report = {
        "schema_version": "l0_same_level_full_input_validation_v1",
        "datasets": results,
        "all_passed": all(row["passed"] for row in results),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in results:
        print(
            f"{row['symbol']}: segments={row['segment_count']} walks={row['final_walk_count']} "
            f"residual={row['final_residual_count']} pending={row['boundary_pending_count']} "
            f"l1_valid={row['l1_sequence_valid']} elapsed={row['elapsed_seconds']}s"
        )
    print(f"report={OUT}")
    if not report["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
