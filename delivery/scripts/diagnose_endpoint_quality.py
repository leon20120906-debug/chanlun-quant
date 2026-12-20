"""Write read-only endpoint diagnostic reports for existing JSON results."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chan_recursive_engine.diagnostics import diagnose_endpoint_quality


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"input JSON must contain an object: {path}")
    return value


def _safe_name(value: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z._-]+", "_", value.strip()).strip("._")
    return normalized or "unnamed"


def _write_new(path: Path, value: Any) -> None:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite diagnostic output: {path}")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Diagnose existing V53 results without reclassification."
    )
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, Any]] = []
    totals: dict[str, int] = {}
    statuses: dict[str, int] = {}
    for raw_path in args.inputs:
        input_path = raw_path.resolve(strict=True)
        input_sha = hashlib.sha256(input_path.read_bytes()).hexdigest().upper()
        result = diagnose_endpoint_quality(_read_json(input_path))
        symbol = str(result.get("symbol") or input_path.parent.name)
        identity = hashlib.sha256(str(input_path).encode("utf-8")).hexdigest()[:12]
        target = output_dir / (
            f"{_safe_name(symbol)}_{identity}_endpoint_quality_diagnostic.json"
        )
        if target.resolve() == input_path:
            raise RuntimeError("diagnostic output cannot overwrite its input")
        _write_new(target, result)
        if hashlib.sha256(input_path.read_bytes()).hexdigest().upper() != input_sha:
            raise RuntimeError(f"input changed during diagnostics: {input_path}")
        for route, count in (
            result["summary"].get("completed_record_route_counts") or {}
        ).items():
            totals[route] = totals.get(route, 0) + int(count)
        status = str(result.get("status") or "incomplete_unverifiable")
        statuses[status] = statuses.get(status, 0) + 1
        written.append(
            {
                "input": str(input_path),
                "input_sha256": input_sha,
                "output": str(target),
                "symbol": symbol,
                "summary": result["summary"],
            }
        )
    summary = {
        "schema_version": "v53_endpoint_quality_diagnostic_batch_v1",
        "read_only": True,
        "automatic_reclassification": False,
        "input_count": len(written),
        "status_counts": dict(sorted(statuses.items())),
        "completed_record_route_counts": dict(sorted(totals.items())),
        "passed": set(statuses) == {"diagnostic_complete"},
        "results": written,
    }
    summary_path = output_dir / "endpoint_quality_diagnostic_summary.json"
    _write_new(summary_path, summary)
    print(json.dumps({"summary": str(summary_path), **summary}, ensure_ascii=False))
    return 0 if summary["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
