from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Aggregate sidepath rule, delivery, MT5, and compile evidence into one gate."""


import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


def _compile_ok(path: Path) -> bool:
    if not path.is_file():
        return False
    data = path.read_bytes()
    for encoding in ("utf-16", "utf-8-sig", "utf-8"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeError:
            continue
    else:
        return False
    return "Result: 0 errors, 0 warnings" in text


def build_readiness_audit(
    *,
    all_inputs: Mapping[str, Any],
    batch: Mapping[str, Any],
    runtime: Mapping[str, Any],
    compile_passed: bool,
    minimum_real_inputs: int = 18,
) -> dict[str, Any]:
    checks = {
        "all_real_inputs_present": int(all_inputs.get("input_count") or 0) >= int(minimum_real_inputs),
        "all_real_inputs_passed": bool(all_inputs.get("all_passed")),
        "all_contracts_passed": all(
            bool((row.get("contract_validation") or {}).get("passed"))
            for row in all_inputs.get("results") or []
        ),
        "production_batch_healthy": (batch.get("health") or {}).get("status") == "healthy",
        "production_batch_no_errors": int(batch.get("error_count") or 0) == 0,
        "production_batch_no_skips": int(batch.get("skipped_count") or 0) == 0,
        "generation_marker_published": int((batch.get("health") or {}).get("expected_mt5_files_per_job") or 0) == 12,
        "mt5_files_valid": int(runtime.get("error_count") or 0) == 0,
        "all_runtime_symbols_have_generation": all(
            bool(row.get("generation_revision")) for row in runtime.get("symbols") or []
        ),
        "mq5_compiles_cleanly": bool(compile_passed),
    }
    core_ready = bool(checks) and all(checks.values())
    runtime_status = str(runtime.get("status") or "unknown")
    active = core_ready and runtime_status == "active"
    status = "active" if active else ("ready_not_attached" if core_ready else "degraded")
    return {
        "schema_version": "sidepath_l0_to_l4_readiness_audit_v1",
        "status": status,
        "core_ready": core_ready,
        "mt5_active": active,
        "checks": checks,
        "failed_checks": [name for name, passed in checks.items() if not passed],
        "runtime_status": runtime_status,
        "real_input_count": int(all_inputs.get("input_count") or 0),
        "production_job_count": int(batch.get("job_count") or 0),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-inputs-report", type=Path, required=True)
    parser.add_argument("--batch-manifest", type=Path, required=True)
    parser.add_argument("--runtime-report", type=Path, required=True)
    parser.add_argument("--compile-log", type=Path, nargs="+", required=True)
    parser.add_argument("--minimum-real-inputs", type=int, default=18)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    all_inputs = json.loads(args.all_inputs_report.read_text(encoding="utf-8"))
    batch = json.loads(args.batch_manifest.read_text(encoding="utf-8"))
    runtime = json.loads(args.runtime_report.read_text(encoding="utf-8"))
    report = build_readiness_audit(
        all_inputs=all_inputs,
        batch=batch,
        runtime=runtime,
        compile_passed=all(_compile_ok(path) for path in args.compile_log),
        minimum_real_inputs=args.minimum_real_inputs,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["core_ready"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
