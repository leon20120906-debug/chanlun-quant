#!/usr/bin/env python3
"""Offline V51 source-package check; never connects to MT5 or a broker."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

EXPECTED_RULE_VERSION = "ver9_legal_whole_priority_v51_cold_recursive_legal_refinement"
REQUIRED_FILES = (
    "delivery/src/chan_recursive_engine/production_api.py",
    "delivery/src/chan_recursive_engine/pipeline/deferred_completion_selection.py",
    "delivery/src/chan_recursive_engine/pipeline/recursive_deferred_refinement.py",
    "delivery/tests/fixtures/v30_xau_confirmed_shape_unconfirmed_tail.json",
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

    if RULE_VERSION != EXPECTED_RULE_VERSION:
        raise AssertionError(f"unexpected rule version: {RULE_VERSION}")
    fixture = root / "delivery/tests/fixtures/v30_xau_confirmed_shape_unconfirmed_tail.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    outcome = build_authoritative_sidepath_outcome(
        rows, symbol="PORTABLE_SMOKE", base_level="1M", force_full=True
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
        for unit in audit.get("unit_audits") or []:
            if unit.get("status") == "pending":
                origin = (unit.get("formed_live_recheck") or {}).get("origin_is_directional_p1_p2_extreme")
                if origin is not True:
                    raise AssertionError(f"{entry['level']} pending origin is not a true p1/p2 extreme")
            elif unit.get("status") == "pass":
                left = (unit.get("endpoint_audit") or {}).get("left_boundary_start_audit") or {}
                if left.get("start_is_directional_extreme") is not True:
                    raise AssertionError(f"{entry['level']} completed origin audit failed")
        levels.append(
            {
                "level": entry["level"],
                "input_count": entry["input_segment_count"],
                "formal_output_count": entry["output_segment_count"],
                "audit_fail_count": audit.get("fail_count"),
            }
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": "v51_portable_clone_smoke_v1",
        "passed": True,
        "rule_version": RULE_VERSION,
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
        with tempfile.TemporaryDirectory(prefix="chan-v51-clone-", dir=temp_parent) as temporary:
            summary = _portable_smoke(root, Path(temporary))
    print("[OK] required source/package files")
    print("[OK] repository-relative imports and formal production API binding")
    print(f"[OK] V51 offline L0-L4 smoke: {len(summary['levels'])} executing levels, 0 audit/contract errors")
    if has_git:
        print("[OK] required files are Git-tracked")
    else:
        print("[OK] ZIP/source package mode (Git tracking check skipped)")
    print("verify_clone: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
