"""Installed-console compatibility proxy for the V8 MT5 runner."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    # An installed wheel may not have the monorepo beside it.  Fail clearly in
    # that case instead of silently falling back to the legacy L1/L2 runner.
    repo_root = Path(__file__).resolve().parents[4]
    target = repo_root / "rust_core" / "scripts" / "run_mt5_periodic_sync.py"
    if not target.is_file():
        print(
            "chan-recursive-mt5-sync requires the V8 monorepo; "
            f"authoritative runner not found at {target}",
            file=sys.stderr,
        )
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
