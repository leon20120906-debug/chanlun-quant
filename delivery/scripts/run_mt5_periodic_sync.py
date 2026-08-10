"""Compatibility wrapper for the authoritative V8 Rust-core runner.

The delivery package no longer owns a second MT5 implementation.  Keeping
this path executable preserves existing scheduled tasks while ensuring they
reach ``rust_core/scripts/run_mt5_periodic_sync.py``.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    target = repo_root / "rust_core" / "scripts" / "run_mt5_periodic_sync.py"
    if not target.is_file():
        print(f"V8 authoritative runner missing: {target}", file=sys.stderr)
        return 2
    return int(
        subprocess.run(
            [sys.executable, str(target), *(list(argv) if argv is not None else sys.argv[1:])],
            cwd=str(repo_root),
            check=False,
        ).returncode
    )


if __name__ == "__main__":
    raise SystemExit(main())
