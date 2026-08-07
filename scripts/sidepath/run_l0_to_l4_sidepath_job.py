from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Run the recoverable L0→L4 side-path production job once."""


import argparse
import json
from pathlib import Path

from _paths import REPO_ROOT, add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_sidepath_job import run_l0_to_l4_sidepath_job  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--segments-key", default="segments")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--stub", required=True)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "output" / "l0_to_l4_sidepath")
    parser.add_argument("--mt5-shadow-dir", type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    source = json.loads(args.input_json.read_text(encoding="utf-8"))
    segments = source.get(args.segments_key)
    if not isinstance(segments, list):
        raise SystemExit(f"input missing list key: {args.segments_key}")
    result = run_l0_to_l4_sidepath_job(
        segments,
        symbol=args.symbol,
        base_level=args.base_level,
        stub=args.stub,
        output_dir=args.output_dir,
        mt5_shadow_dir=args.mt5_shadow_dir,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
