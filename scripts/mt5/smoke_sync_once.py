from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import argparse
import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _paths import DELIVERY_SRC, RUST_CORE_ROOT  # noqa: E402

SRC = RUST_CORE_ROOT / "src"
for _path in (DELIVERY_SRC, SRC):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import mt5_sync_engine  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a minimal MT5 -> Rust/Python -> JSON smoke sync without touching real MT5 Files by default.")
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--output-dir", type=Path, default=None, help="Local output dir; defaults to a temp directory.")
    parser.add_argument("--mt5-dir", type=Path, default=None, help="MT5 Files output dir; defaults to a temp directory, not the real terminal dir.")
    parser.add_argument(
        "--rust-bin",
        type=Path,
        default=None,
        help="Optional explicit seg_runner; otherwise release then debug is selected.",
    )
    parser.add_argument("--auxiliary", action="store_true", help="Also build auxiliary BSP/EA exports.")
    args = parser.parse_args()

    if args.rust_bin is not None:
        candidates = [args.rust_bin]
    else:
        candidates = [
            RUST_CORE_ROOT / "target" / "release" / "seg_runner.exe",
            RUST_CORE_ROOT / "target" / "release" / "seg_runner",
            RUST_CORE_ROOT / "target" / "debug" / "seg_runner.exe",
            RUST_CORE_ROOT / "target" / "debug" / "seg_runner",
        ]
    rust_bin = next((path.resolve() for path in candidates if path.exists()), None)
    cache_filter = (
        rust_bin.parent
        / ("cache_filter.exe" if rust_bin.suffix.lower() == ".exe" else "cache_filter")
        if rust_bin
        else None
    )
    if rust_bin is None or cache_filter is None or not cache_filter.exists():
        print(
            json.dumps(
                {
                    "status": "failed",
                    "reason": "missing_rust_bins",
                    "required": [str(path) for path in candidates]
                    + ([str(cache_filter)] if cache_filter else []),
                    "fix": f"cargo build --manifest-path {RUST_CORE_ROOT / 'Cargo.toml'} --workspace --bins",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2

    end = datetime.now().date()
    start = end - timedelta(days=max(1, int(args.days)))
    output_dir = args.output_dir or Path(tempfile.mkdtemp(prefix="chan_mt5_smoke_out_"))
    mt5_dir = args.mt5_dir or Path(tempfile.mkdtemp(prefix="chan_mt5_smoke_files_"))

    result = mt5_sync_engine.process_symbol(
        {
            "symbol": args.symbol,
            "base_level": args.base_level,
            "output_dir": str(output_dir),
            "mt5_dir": str(mt5_dir),
            "rust_bin": str(rust_bin),
            "window_days": 2,
            "overlap_days": 0,
            "fetch_chunk_days": 1,
            "max_depth": 2,
            "start_date": start.strftime("%Y-%m-%d"),
            "end_date": end.strftime("%Y-%m-%d"),
            "rust_timeout_seconds": 120,
            "fetch_chunk_timeout_seconds": 30,
            "auxiliary_enabled": bool(args.auxiliary),
        }
    )
    files = sorted(path.name for path in mt5_dir.glob("*.json"))
    print(
        json.dumps(
            {
                "result": result,
                "output_dir": str(output_dir),
                "mt5_dir": str(mt5_dir),
                "mt5_file_count": len(files),
                "mt5_files": files,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result.get("status") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
