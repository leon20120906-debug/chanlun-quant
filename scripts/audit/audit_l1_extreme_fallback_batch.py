from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402
add_project_paths()
sys.path.insert(0, str(ENGINE))

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks  # noqa: E402

DEFAULT_SYNC_DIR = ROOT / "rust_core" / "artifacts" / "mt5_sync"
DEFAULT_OUT = ROOT / "artifacts" / "l0_trend_visualization" / "l1_extreme_fallback_batch_audit_latest500.json"


def _load_segments(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("segments") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("missing list payload or `segments` list")
    return [dict(row) for row in rows]


def _audit_one(path: Path, *, latest_count: int) -> dict[str, Any]:
    segments = _load_segments(path)
    sample = segments[-latest_count:] if len(segments) > latest_count else segments
    result = classify_l0_same_level_walks(sample)
    l1 = result.get("l1_confirmation") or {}
    validation = l1.get("validation") or {}
    return {
        "symbol_dir": path.parent.name,
        "path": str(path),
        "status": "ok",
        "source_segment_count": int(len(segments)),
        "sample_segment_count": int(len(sample)),
        "confirmed_l1_count": int(l1.get("confirmed_l1_count") or 0),
        "candidate_l1_count": int(l1.get("candidate_l1_count") or 0),
        "normalization_repair_count": int(l1.get("normalization_repair_count") or 0),
        "strict_pending_l1_count": int(l1.get("strict_pending_l1_count") or 0),
        "is_valid_confirmed_l1_sequence": bool(validation.get("is_valid_confirmed_l1_sequence")),
        "same_direction_violation_count": int(
            len(validation.get("confirmed_contiguous_direction_alternation_violations") or [])
        ),
        "even_l1_count": int(len(validation.get("confirmed_even_l1_segment_ids") or [])),
        "endpoint_weak_count": int(validation.get("effective_endpoint_weak_count") or 0),
        "endpoint_weak_ids": [int(value) for value in validation.get("effective_endpoint_weak_ids") or []],
        "endpoint_adjusted_count": int(validation.get("effective_endpoint_adjusted_count") or 0),
        "shared_turn_anchor_count": int(l1.get("shared_turn_anchor_count") or 0),
        "shared_turn_anchor_pending_count": int(l1.get("shared_turn_anchor_pending_count") or 0),
        "visual_turn_anchor_gap_count": int(validation.get("confirmed_l1_visual_turn_anchor_gap_count") or 0),
        "full_coverage": bool(validation.get("confirmed_full_l0_coverage")),
        "duplicate_count": int(len(validation.get("confirmed_duplicate_l0_segment_indices") or [])),
        "unknown_count": int(len(validation.get("confirmed_unknown_l0_segment_indices") or [])),
    }


def build_audit(sync_dir: Path, *, latest_count: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for path in sorted(sync_dir.rglob("*_L0_full.json")):
        try:
            rows.append(_audit_one(path, latest_count=latest_count))
        except Exception as exc:  # pragma: no cover - defensive batch reporting
            rows.append(
                {
                    "symbol_dir": path.parent.name,
                    "path": str(path),
                    "status": "error",
                    "error": repr(exc),
                }
            )

    ok_rows = [row for row in rows if row.get("status") == "ok"]
    return {
        "schema_version": "l1_extreme_fallback_batch_audit_v1",
        "sample_policy": f"latest_{int(latest_count)}_l0_segments_per_L0_full_json_or_all_if_less",
        "sync_dir": str(sync_dir),
        "file_count": int(len(rows)),
        "ok_count": int(len(ok_rows)),
        "error_count": int(sum(row.get("status") == "error" for row in rows)),
        "invalid_count": int(sum(not bool(row.get("is_valid_confirmed_l1_sequence")) for row in ok_rows)),
        "same_direction_violation_total": int(sum(int(row.get("same_direction_violation_count") or 0) for row in ok_rows)),
        "even_l1_total": int(sum(int(row.get("even_l1_count") or 0) for row in ok_rows)),
        "endpoint_weak_total": int(sum(int(row.get("endpoint_weak_count") or 0) for row in ok_rows)),
        "shared_turn_anchor_pending_total": int(
            sum(int(row.get("shared_turn_anchor_pending_count") or 0) for row in ok_rows)
        ),
        "visual_turn_anchor_gap_total": int(
            sum(int(row.get("visual_turn_anchor_gap_count") or 0) for row in ok_rows)
        ),
        "coverage_failure_count": int(sum(not bool(row.get("full_coverage")) for row in ok_rows)),
        "duplicate_total": int(sum(int(row.get("duplicate_count") or 0) for row in ok_rows)),
        "unknown_total": int(sum(int(row.get("unknown_count") or 0) for row in ok_rows)),
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch audit the L1 final extreme fallback over MT5 L0_full files.")
    parser.add_argument("--sync-dir", type=Path, default=DEFAULT_SYNC_DIR)
    parser.add_argument("--latest-count", type=int, default=500)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--fail-on-core-violations", action="store_true")
    args = parser.parse_args()

    payload = build_audit(args.sync_dir, latest_count=args.latest_count)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"files={payload['file_count']} ok={payload['ok_count']} errors={payload['error_count']}")
    print(
        "invalid={invalid_count} same_direction={same_direction_violation_total} "
        "even={even_l1_total} weak={endpoint_weak_total} "
        "anchor_pending={shared_turn_anchor_pending_total} anchor_gaps={visual_turn_anchor_gap_total} "
        "coverage_fail={coverage_failure_count} duplicates={duplicate_total} unknown={unknown_total}".format(**payload)
    )
    print(f"json={args.json_out}")

    if args.fail_on_core_violations and (
        int(payload["error_count"]) > 0
        or int(payload["invalid_count"]) > 0
        or int(payload["same_direction_violation_total"]) > 0
        or int(payload["even_l1_total"]) > 0
        or int(payload["coverage_failure_count"]) > 0
        or int(payload["duplicate_total"]) > 0
        or int(payload["unknown_total"]) > 0
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
