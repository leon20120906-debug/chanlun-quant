from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Run the optimized L0-L4 sidepath gate over every available L0_full input."""


import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from _paths import add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_delivery import build_l0_to_l4_delivery  # noqa: E402
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (  # noqa: E402
    validate_l0_to_l4_sidepath_bundle,
)


def _validate_one(path_text: str) -> dict[str, Any]:
    path = Path(path_text)
    suffix = "_L0_full.json"
    stub = path.name[: -len(suffix)]
    symbol = stub.removesuffix("_KL_TYPE_K_1M")
    started = time.perf_counter()
    rows = json.loads(path.read_text(encoding="utf-8"))["segments"]
    bundle = build_l0_to_l4_delivery(rows, symbol=symbol, base_level="1M")
    gate = (bundle.get("manifest") or {}).get("quality_gate") or {}
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    levels = bundle.get("levels") or {}
    return {
        "symbol": symbol,
        "stub": stub,
        "input_path": str(path),
        "input_segment_count": len(rows),
        "level_segment_counts": {level: int((levels.get(level) or {}).get("segment_count") or 0) for level in ("L0", "L1", "L2", "L3", "L4")},
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "passed": bool(gate.get("sidepath_production_ready")) and bool(contract.get("passed")),
        "quality_gate": gate,
        "contract_validation": contract,
        "severe_anomalies": [row for row in bundle.get("anomalies") or [] if row.get("severity") == "severe"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-output-dir", type=Path, required=True)
    parser.add_argument("--max-workers", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    paths = sorted(args.main_output_dir.glob("*/*_L0_full.json"), key=lambda path: path.name)
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=max(1, int(args.max_workers))) as pool:
        futures = {pool.submit(_validate_one, str(path)): path for path in paths}
        for future in as_completed(futures):
            path = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append(
                    {
                        "symbol": path.name.removesuffix("_KL_TYPE_K_1M_L0_full.json"),
                        "input_path": str(path),
                        "passed": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
    results.sort(key=lambda row: str(row.get("symbol") or ""))
    report = {
        "schema_version": "sidepath_all_inputs_validation_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_count": len(paths),
        "passed_count": sum(bool(row.get("passed")) for row in results),
        "failed_count": sum(not bool(row.get("passed")) for row in results),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "all_passed": bool(results) and all(bool(row.get("passed")) for row in results),
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in results:
        print(f"{row.get('symbol')}: passed={row.get('passed')} counts={row.get('level_segment_counts', {})} elapsed={row.get('elapsed_seconds', 0)}s")
    print(f"all_passed={report['all_passed']} report={args.output}")
    if not report["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
