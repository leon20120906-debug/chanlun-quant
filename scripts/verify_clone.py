#!/usr/bin/env python3
"""Offline clone self-check for GitHub users (no MT5 / no network required)."""
from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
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

    checks = {
        "delivery_src": (DELIVERY_SRC / "chan_recursive_engine").is_dir(),
        "rust_cargo": (RUST_CORE_ROOT / "Cargo.toml").is_file(),
        "mql": MQL_ROOT.is_dir() and any(MQL_ROOT.glob("*.mq5")),
        "pytest_ini": (REPO_ROOT / "pytest.ini").is_file(),
        "templates_mt5": (REPO_ROOT / "rust_core/config/mt5_sync.local.template.json").is_file(),
    }
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
        if not ok:
            errors.append(name)

    try:
        import chan_recursive_engine  # noqa: F401
        import mt5_sync_engine  # noqa: F401
        from mt5_sync_support.higher_level import HIGHER_LEVEL_ENGINES

        assert "sidepath" in HIGHER_LEVEL_ENGINES
        print("[OK] python imports")
    except Exception as exc:  # pragma: no cover
        print(f"[FAIL] python imports: {exc}")
        errors.append("imports")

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
    print("verify_clone: PASS")
    print("repo:", REPO_ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
