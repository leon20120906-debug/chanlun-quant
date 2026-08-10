#!/usr/bin/env python3
"""Offline clone self-check for GitHub users (no MT5 / no network required)."""
from __future__ import annotations

import sys
import argparse
import subprocess
from pathlib import Path


REQUIRED_TRACKED_FILES = (
    "delivery/src/chan_recursive_engine/production_api.py",
    "delivery/tests/fixtures/same_level_l1_minor_endpoint_regression.json",
    "delivery/tests/test_production_api.py",
    "run_mt5_sync_half_hourly.bat",
    "run_mt5_sync_once.bat",
    "setup_new_machine.cmd",
    "rust_core/src/chan_bsp/online/l0_trend_turn_anchor.py",
    "rust_core/src/mt5_sync_support/sidepath_observers.py",
    "rust_core/src/mt5_sync_support/sidepath_transaction.py",
    "rust_core/tests/test_bsp_causal_second_observer.py",
    "rust_core/tests/test_bsp_original_style_first_second.py",
    "scripts/audit/run_bsp_candidate_window_pilot.py",
    "scripts/run_bsp_candidate_window_pilot.py",
    "tests/test_bsp_candidate_window_pilot.py",
    "tests/test_ver8_repository_contract.py",
)


def _untracked_required_files(repo_root: Path) -> list[str]:
    missing: list[str] = []
    for relative in REQUIRED_TRACKED_FILES:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "--error-unmatch", "--", relative],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            missing.append(relative)
    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline V8 tracked-clone self-check")
    parser.add_argument(
        "--require-tracked",
        action="store_true",
        help="fail when required V8 files are present but not Git-tracked",
    )
    args = parser.parse_args(argv)
    scripts = Path(__file__).resolve().parent
    sys.path.insert(0, str(scripts))
    from _paths import (  # noqa: E402
        DELIVERY_SRC,
        MQL_ROOT,
        REPO_ROOT,
        RUST_CORE_ROOT,
        add_project_paths,
    )

    add_project_paths()
    errors: list[str] = []

    untracked_required = _untracked_required_files(REPO_ROOT)
    if untracked_required:
        print("[WARN] required files are present but untracked:")
        for relative in untracked_required:
            print(f"       {relative}")
        if args.require_tracked:
            errors.append("required_tracked_files")
    else:
        print("[OK] required V8 files are Git-tracked")

    checks = {
        "delivery_src": (DELIVERY_SRC / "chan_recursive_engine").is_dir(),
        "rust_cargo": (RUST_CORE_ROOT / "Cargo.toml").is_file(),
        "mql": MQL_ROOT.is_dir() and any(MQL_ROOT.glob("*.mq5")),
        "pytest_ini": (REPO_ROOT / "pytest.ini").is_file(),
        "templates_mt5": (REPO_ROOT / "rust_core/config/mt5_sync.local.template.json").is_file(),
        "default_sidepath": False,
        "production_api": (DELIVERY_SRC / "chan_recursive_engine/production_api.py").is_file(),
        "transaction_boundary": all(
            (RUST_CORE_ROOT / "src/mt5_sync_support" / name).is_file()
            for name in ("sidepath_transaction.py", "sidepath_observers.py")
        ),
        "delivery_entry_delegates": False,
        "half_hourly_compat_entry": (REPO_ROOT / "run_mt5_sync_half_hourly.bat").is_file(),
        "maintenance_sync_marker": False,
        "mql_sidepath": all(
            (MQL_ROOT / name).is_file()
            for name in (
                "DrawChanSidepathL0L4.mq5",
                "DrawChanSidepathCentersL0L4.mq5",
                "ChanMt5Common.mqh",
            )
        ),
    }
    try:
        import json

        defaults = json.loads(
            (REPO_ROOT / "rust_core/config/mt5_sync.defaults.json").read_text(
                encoding="utf-8"
            )
        )
        checks["default_sidepath"] = (
            str(defaults.get("higher_level_engine") or "").lower() == "sidepath"
        )
    except Exception:
        checks["default_sidepath"] = False
    try:
        once = (REPO_ROOT / "delivery/scripts/run_mt5_sync_once.cmd").read_text(
            encoding="utf-8"
        )
        periodic = (
            REPO_ROOT / "delivery/scripts/run_mt5_sync_half_hourly.cmd"
        ).read_text(encoding="utf-8")
        checks["delivery_entry_delegates"] = (
            "rust_core\\run_once.cmd" in once
            and "rust_core\\run_half_hourly.cmd" in periodic
        )
        marker = (REPO_ROOT / "scripts/_sync_from_ver7.py").read_text(
            encoding="utf-8"
        )
        checks["maintenance_sync_marker"] = "MAINTENANCE_ONLY = True" in marker
    except (OSError, UnicodeError):
        checks["delivery_entry_delegates"] = False
        checks["maintenance_sync_marker"] = False
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
        if not ok:
            errors.append(name)

    try:
        import chan_recursive_engine  # noqa: F401
        from chan_recursive_engine.production_api import expected_mt5_output_files
        import mt5_sync_engine  # noqa: F401
        from mt5_sync_support.higher_level import HIGHER_LEVEL_ENGINES

        assert "sidepath" in HIGHER_LEVEL_ENGINES
        assert len(expected_mt5_output_files("sidepath")) == 12
        assert len(expected_mt5_output_files("legacy")) == 5
        print("[OK] python imports")
    except Exception as exc:  # pragma: no cover
        print(f"[FAIL] python imports: {exc}")
        errors.append("imports")

    direct_pipeline_imports = []
    for source in (RUST_CORE_ROOT / "src").rglob("*.py"):
        if "__pycache__" in source.parts:
            continue
        try:
            text = source.read_text(encoding="utf-8")
        except OSError:
            continue
        if "chan_recursive_engine.pipeline" in text:
            direct_pipeline_imports.append(str(source.relative_to(REPO_ROOT)))
    if direct_pipeline_imports:
        print("[FAIL] direct pipeline imports:", ", ".join(direct_pipeline_imports))
        errors.append("direct_pipeline_imports")
    else:
        print("[OK] rust_core production facade boundary")

    rust_bin = RUST_CORE_ROOT / "target" / "release" / "seg_runner.exe"
    if not rust_bin.is_file():
        rust_bin = RUST_CORE_ROOT / "target" / "release" / "seg_runner"
    if rust_bin.is_file():
        print(f"[OK] rust binary {rust_bin.name}")
    else:
        print("[WARN] rust binary not built yet (optional for pure-Python checks)")
        print("       cargo build --manifest-path rust_core/Cargo.toml --workspace --bins --release")

    if errors:
        print("FAILED:", ", ".join(errors))
        return 1
    if untracked_required:
        print("verify_clone: PASS (workspace checks only; not a fresh-clone verification)")
    else:
        print("verify_clone: PASS")
    print("repo:", REPO_ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
