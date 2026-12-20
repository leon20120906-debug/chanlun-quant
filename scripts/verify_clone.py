#!/usr/bin/env python3
"""Offline V71 R4F source-package check; never connects to MT5 or a broker."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

EXPECTED_RULE_VERSION = "ver9_v71_r4f_guarded_chronological"
REQUIRED_FILES = (
    "delivery/src/chan_recursive_engine/production_api.py",
    "delivery/src/chan_recursive_engine/pipeline/r4f/production.py",
    "delivery/src/chan_recursive_engine/pipeline/r4f/v71.py",
    "delivery/src/chan_recursive_engine/pipeline/r4f/l1_watch.py",
    "delivery/src/chan_recursive_engine/_release.py",
    "rust_core/src/mt5_sync_support/link_health.py",
    "rust_core/src/mt5_sync_support/mt5_broker.py",
    "rust_core/src/mt5_sync_support/bsp_dashboard.py",
    "rust_core/src/mt5_sync_support/forming_centers.py",
    "rust_core/scripts/run_mt5_minute_monitor.py",
    "rust_core/scripts/start_mt5_runtime.ps1",
    "scripts/v71_r4f/run_round.py",
    "run_v71_r4f_18_offline.cmd",
    "native_binding/Cargo.toml",
    "delivery/mql/ChanBspBoard.mqh",
    "delivery/mql/ChanBspFocus.mqh",
    "delivery/mql/ChanFractalBsp.mqh",
    "delivery/mql/DrawChanBspChart.mq5",
    "delivery/mql/DrawChanLinesv1_v2.mq5",
    "delivery/src/chan_recursive_engine/pipeline/recursive_deferred_refinement.py",
    "delivery/tests/fixtures/ver9_xauusd_l0.json",
    "delivery/mql/DrawChanSidepathL0L4.mq5",
    "delivery/mql/DrawChanSidepathCentersL0L4.mq5",
    "delivery/mql/ChanMt5Common.mqh",
    "rust_core/Cargo.toml",
    "rust_core/Cargo.lock",
    "rust_core/crates/chan-tools/src/bin/seg_runner.rs",
    "rust_core/crates/chan-tools/src/bin/cache_filter.rs",
    "rust_core/scripts/verify_mt5_runtime.py",
    "rust_core/config/mt5_sync.18.json",
    "run_mt5_sync_18_once.cmd",
    "run_mt5_sync_18_half_hourly.cmd",
    "run_mt5_sync_once.bat",
    "run_mt5_sync_half_hourly.bat",
    "setup_new_machine.cmd",
)


def _tracked_failures(root: Path) -> tuple[bool, list[str]]:
    if not (root / ".git").exists():
        return False, []
    failures: list[str] = []
    for relative in REQUIRED_FILES:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--error-unmatch", "--", relative],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            failures.append(relative)
    return True, failures


def _portable_smoke(root: Path, output_dir: Path) -> dict:
    sys.path[:0] = [str(root / "delivery/src"), str(root / "rust_core/src"), str(root / "scripts")]
    from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
    from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
        validate_l0_to_l4_sidepath_bundle,
    )
    from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome

    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization
    from chan_recursive_engine.production_api import MT5_L2_OUTPUT_SCOPE, mt5_sidepath_algorithm_revision

    if RULE_VERSION != EXPECTED_RULE_VERSION:
        raise AssertionError(f"unexpected rule version: {RULE_VERSION}")
    fixture = root / "delivery/tests/fixtures/ver9_xauusd_l0.json"
    rows = json.loads(fixture.read_bytes())["segments"][:180]
    if len(rows) != 180:
        raise AssertionError("incomplete offline fixture")
    with use_cold_full_initialization(enabled=True):
        outcome = build_authoritative_sidepath_outcome(
            rows, symbol="XAUUSD", base_level="1M", force_full=True, output_scope=MT5_L2_OUTPUT_SCOPE,
        )
    contract = validate_l0_to_l4_sidepath_bundle(outcome["bundle"])
    if not contract.get("passed") or contract.get("error_count"):
        raise AssertionError(f"sidepath contract failed: {contract.get('errors')}")

    levels: list[dict] = []
    for entry in outcome["report"]["levels"]:
        validation = entry["validation"]
        for key in (
            "confirmed_plus_pending_exactly_covers_input",
            "no_internal_pending_gap",
            "no_same_direction_adjacent_walk",
            "l1_projection_sequence_valid",
        ):
            if validation.get(key) is not True:
                raise AssertionError(f"{entry['level']} failed {key}")
        payload = entry["payload"]
        if payload.get("rule_version") != EXPECTED_RULE_VERSION:
            raise AssertionError(f"{entry['level']} rule version mismatch")
        audit = (payload.get("fallback_repair") or {}).get("after_audit") or {}
        if audit.get("fail_count") != 0:
            raise AssertionError(f"{entry['level']} audit failures: {audit.get('failed_units')}")
        if payload["r4f"]["status"] != "complete" or not audit.get("source_revision"):
            raise AssertionError(f"{entry['level']} incomplete R4F audit")
        for unit in payload["final_units"]:
            if unit["unit_type"] == "boundary_pending":
                if unit["is_sure"] is not False or not unit["recursive_projection_blocked"]:
                    raise AssertionError("pending tail acquired formal rights")
            elif unit["unit_type"] == "walk":
                if not unit.get("completion_confirmation_witness") or not unit.get("r4f_edge"):
                    raise AssertionError("missing confirmation evidence")
        levels.append(
            {
                "level": entry["level"],
                "input_count": entry["input_segment_count"],
                "formal_output_count": entry["output_segment_count"],
                "audit_fail_count": audit.get("fail_count"),
            }
        )
    if [e["level"] for e in levels] != ["L0", "L1", "L2"] or not levels[1]["formal_output_count"]:
        raise AssertionError("missing L0/L1/L2 execution or formal L2 output")
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": "v71_r4f_portable_clone_smoke_v1",
        "passed": True,
        "rule_version": RULE_VERSION,
        "algorithm_revision": mt5_sidepath_algorithm_revision(),
        "contract_error_count": contract["error_count"],
        "levels": levels,
        "mt5_or_broker_contacted": False,
    }
    (output_dir / "verify_clone.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-tracked", action="store_true")
    parser.add_argument("--smoke-output-dir", type=Path)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    missing = [relative for relative in REQUIRED_FILES if not (root / relative).is_file()]
    if missing:
        print("[FAIL] missing required files:", ", ".join(missing))
        return 1

    has_git, untracked = _tracked_failures(root)
    if args.require_tracked and not has_git:
        print("[FAIL] --require-tracked requires a Git checkout; use it after clone, not from ZIP")
        return 1
    if untracked:
        print("[FAIL] required files are untracked:", ", ".join(untracked))
        return 1

    os.environ.update(CHAN_MT5_R4F="1", CHAN_L0_RULESET="ver9", CHAN_L0_ENDPOINT_POLICY="legacy_compatible",
                      CHAN_INCREMENTAL_SCOPE="pending_only", CHAN_PENDING_WINDOW_L2_COUNT="2")
    from _paths import DELIVERY_SRC, MQL_ROOT, RUST_CORE_ROOT, add_project_paths

    add_project_paths()
    import chan_recursive_engine  # noqa: F401
    import mt5_sync_engine  # noqa: F401
    from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome
    from mt5_sync_support import higher_level

    if DELIVERY_SRC != root / "delivery/src" or RUST_CORE_ROOT != root / "rust_core":
        print("[FAIL] repository-relative path resolution")
        return 1
    if not MQL_ROOT.is_dir():
        print("[FAIL] MQL source directory")
        return 1
    if higher_level.build_authoritative_l0_to_l4_outcome is not build_authoritative_sidepath_outcome:
        print("[FAIL] higher_level is not bound to the production API outcome builder")
        return 1

    if args.smoke_output_dir:
        summary = _portable_smoke(root, args.smoke_output_dir.resolve())
    else:
        temp_parent = Path(os.environ.get("TMPDIR") or os.environ.get("TEMP") or tempfile.gettempdir())
        with tempfile.TemporaryDirectory(prefix="chan-v71-clone-", dir=temp_parent) as temporary:
            summary = _portable_smoke(root, Path(temporary))
    print("[OK] required source/package files")
    print("[OK] repository-relative imports and formal production API binding")
    print(f"[OK] V71 R4F offline L0-L2 smoke: {len(summary['levels'])} executing levels, 0 audit/contract errors")
    if has_git:
        print("[OK] required files are Git-tracked")
    else:
        print("[OK] ZIP/source package mode (Git tracking check skipped)")
    print("verify_clone: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
