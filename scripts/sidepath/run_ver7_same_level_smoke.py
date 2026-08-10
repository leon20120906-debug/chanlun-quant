from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Run one V8 L0→L4 authoritative smoke from a saved L0 fixture. The filename is a compatibility shim."""


import argparse
import json
from pathlib import Path

from _paths import REPO_ROOT, add_project_paths

add_project_paths(include_rust_py=True)

from mt5_sync_support.higher_level import run_sidepath_high_level  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        type=Path,
        default=REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json",
    )
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "output" / "v8_smoke")
    args = parser.parse_args()

    payload = json.loads(args.input.read_text(encoding="utf-8-sig"))
    segments = payload.get("segments")
    if not isinstance(segments, list):
        raise ValueError(f"input missing segments[]: {args.input}")
    stub = f"{args.symbol}_KL_TYPE_K_{args.base_level}"
    symbol_dir = args.output_dir / stub
    mt5_dir = args.output_dir / "mt5"
    result = run_sidepath_high_level(
        segments,
        symbol=args.symbol,
        base_level=args.base_level,
        stub=stub,
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        mode="sidepath",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
