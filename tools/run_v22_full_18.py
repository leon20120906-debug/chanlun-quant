"""Run the frozen 18-symbol inputs through the current V22 L0->L4 path.

This script writes only under ``var/v22_full_18``. It does not publish MT5
files and does not mutate the saved inputs.
"""
from __future__ import annotations

import json
import os
import shutil
import argparse
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUT_ROOT = ROOT / "data" / "v22" / "inputs"
OUTPUT_ROOT = ROOT / "var" / "v22_full_18"
sys.path[:0] = [str(ROOT), str(ROOT / "delivery" / "src"), str(ROOT / "rust_core" / "src"), str(ROOT / "scripts")]
os.environ["CHAN_L0_RULESET"] = "ver9"
os.environ["CHAN_L0_ENDPOINT_POLICY"] = "legacy_compatible"

from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    sidepath_algorithm_revision,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (  # noqa: E402
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION  # noqa: E402
from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome  # noqa: E402

from generate_same_level_recursive import render_combined
from tools import v22_report_rendering as _RENDER
from tools.v22_batch_support import (
    save_json, formal_audit_failures, bundle_counts, write_batch_reports,
)


def input_rows(path: Path) -> tuple[str, str, list[dict]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    symbol = str(payload.get("symbol") or path.parent.name.removesuffix("_KL_TYPE_K_1M"))
    base_level = str(payload.get("base_level") or "1M")
    rows = payload.get("segments")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"missing segments: {path}")
    return symbol, base_level, [dict(row) for row in rows]


def exact_once(report: dict) -> list[dict]:
    checks = []
    for entry in report.get("levels") or []:
        payload = entry.get("payload") or {}
        actual = [i for unit in payload.get("final_units") or [] for i in unit.get("segment_indices") or []]
        expected = [row.get("idx") for row in payload.get("segments") or []]
        checks.append({
            "level": entry.get("level"),
            "exact_once": actual == expected and len(actual) == len(set(actual)),
            "input_count": len(expected),
            "covered_count": len(actual),
        })
    if not all(item["exact_once"] for item in checks):
        raise AssertionError(f"coverage failure: {checks}")
    return checks


def run_one(input_path: Path, revision: str) -> dict:
    symbol, base_level, rows = input_rows(input_path)
    stub = input_path.parent.name
    output_dir = OUTPUT_ROOT / "evidence" / stub
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(input_path, output_dir / "input.json")
    started = time.perf_counter()
    print(json.dumps({"phase": "start", "symbol": symbol, "rows": len(rows)}, ensure_ascii=False), flush=True)
    outcome = build_authoritative_sidepath_outcome(
        rows, symbol=symbol, base_level=base_level, force_full=True,
    )
    if sidepath_algorithm_revision() != revision:
        raise RuntimeError("algorithm revision changed during run")
    bundle = outcome["bundle"]
    report = outcome["report"]
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    coverage = exact_once(report)
    audit_failures = formal_audit_failures(bundle)
    save_json(output_dir / "bundle.json", bundle)
    save_json(output_dir / "analysis_report.json", report)
    save_json(output_dir / "contract.json", contract)
    local_json = output_dir / "json"
    write_l0_to_l4_delivery(bundle, output_dir=local_json, stub=stub, write_full=False)
    summary = _RENDER.summarize_levels(report)
    counts, centers = bundle_counts(bundle)
    rule_version = str(((report.get("levels") or [{}])[0].get("payload") or {}).get("rule_version") or RULE_VERSION)
    chart = _RENDER.chart_payload(
        symbol=symbol,
        source={"source_segments_total": len(rows)},
        rows=rows,
        report=report,
        bundle=bundle,
        contract=contract,
        summary=summary,
        previous={},
        elapsed=time.perf_counter() - started,
        revision=revision,
        rule_version=rule_version,
    )
    chart["source_label"] = "保存全历史 L0 输入；V22 离线重算，未读取新行情"
    chart["validation_note"] = "V22 全量 L0→L4；未发布 MT5 文件。"
    save_json(output_dir / "chart_data.json", chart)
    (output_dir / "partition.html").write_text(_RENDER.render_symbol_html(chart), encoding="utf-8")
    combined = dict(report)
    combined["symbol"] = symbol
    combined["rule_version"] = rule_version
    (output_dir / "combined.html").write_text(render_combined(combined), encoding="utf-8")
    elapsed = round(time.perf_counter() - started, 3)
    result = {
        "symbol": symbol,
        "base_level": base_level,
        "stub": stub,
        "input": str(input_path),
        "input_count": len(rows),
        "status": "ready" if contract.get("passed") and not any(audit_failures.values()) else "blocked_by_contract",
        "contract_passed": bool(contract.get("passed")),
        "contract_error_count": len(contract.get("errors") or []),
        "audit_failures": audit_failures,
        "coverage": coverage,
        "level_counts": counts,
        "center_counts": centers,
        "forming": summary.get("forming") or [],
        "residuals": summary.get("residuals") or [],
        "rule_version": rule_version,
        "algorithm_revision": revision,
        "elapsed_seconds": elapsed,
        "files": {
            "bundle": str(output_dir / "bundle.json"),
            "contract": str(output_dir / "contract.json"),
            "partition_html": str(output_dir / "partition.html"),
            "combined_html": str(output_dir / "combined.html"),
        },
    }
    save_json(output_dir / "result.json", result)
    print(json.dumps({"phase": "done", **{k: result[k] for k in ("symbol", "status", "level_counts", "contract_error_count", "elapsed_seconds")}}, ensure_ascii=False), flush=True)
    return result


def main() -> None:
    global INPUT_ROOT, OUTPUT_ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-root', type=Path, default=INPUT_ROOT)
    parser.add_argument('--output-root', type=Path, default=OUTPUT_ROOT)
    args = parser.parse_args()
    INPUT_ROOT, OUTPUT_ROOT = args.input_root.resolve(), args.output_root.resolve()
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    revision = sidepath_algorithm_revision()
    inputs = sorted(INPUT_ROOT.glob("*/input.json"), key=lambda path: path.parent.name)
    if len(inputs) != 18:
        raise RuntimeError(f"expected 18 input.json files, found {len(inputs)}")
    manifest = {
        "status": "running",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "rule_version": RULE_VERSION,
        "algorithm_revision": revision,
        "input_root": str(INPUT_ROOT),
        "output_root": str(OUTPUT_ROOT),
        "symbol_count": len(inputs),
        "results": [],
    }
    save_json(OUTPUT_ROOT / "manifest.json", manifest)
    started = time.perf_counter()
    for index, input_path in enumerate(inputs, start=1):
        try:
            result = run_one(input_path, revision)
        except Exception as exc:
            symbol = input_path.parent.name.removesuffix("_KL_TYPE_K_1M")
            result = {"symbol": symbol, "stub": input_path.parent.name, "status": "failed", "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()}
            save_json(OUTPUT_ROOT / "evidence" / input_path.parent.name / "result.json", result)
            print(json.dumps({"phase": "failed", **result}, ensure_ascii=False), flush=True)
        manifest["results"].append(result)
        manifest["completed"] = index
        manifest["elapsed_seconds"] = round(time.perf_counter() - started, 3)
        save_json(OUTPUT_ROOT / "manifest.json", manifest)
    manifest["status"] = "complete" if all(item.get("status") == "ready" for item in manifest["results"]) else "partial"
    manifest["ready_count"] = sum(item.get("status") == "ready" for item in manifest["results"])
    manifest["failed_count"] = len(manifest["results"]) - manifest["ready_count"]
    manifest["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    save_json(OUTPUT_ROOT / "manifest.json", manifest)
    write_batch_reports(
        manifest['results'], revision, RULE_VERSION,
        output_root=OUTPUT_ROOT, input_root=INPUT_ROOT,
        elapsed_seconds=manifest['elapsed_seconds'],
    )
    print(json.dumps({"phase": "finished", "status": manifest["status"], "ready": manifest["ready_count"], "total": 18, "elapsed_seconds": manifest["elapsed_seconds"], "report": str(OUTPUT_ROOT / "report.html")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
