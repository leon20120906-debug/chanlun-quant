from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Generate additive, atomic L0→L4 side-path delivery files."""


import argparse
import json
import traceback
import os
from pathlib import Path

from _paths import REPO_ROOT, add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    build_l0_to_l4_delivery,
    write_l0_to_l4_delivery,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate stable additive L0→L4 side-path files.")
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--segments-key", default="segments")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--stub", required=True)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "artifacts" / "l0_to_l4_sidepath")
    args = parser.parse_args()
    source = json.loads(args.input_json.read_text(encoding="utf-8"))
    segments = source.get(args.segments_key)
    if not isinstance(segments, list):
        raise SystemExit(f"input missing list key: {args.segments_key}")
    try:
        bundle = build_l0_to_l4_delivery(segments, symbol=args.symbol, base_level=args.base_level)
        paths = write_l0_to_l4_delivery(bundle, output_dir=args.output_dir, stub=args.stub)
    except Exception as exc:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        error_path = args.output_dir / f"{args.stub}_L0_to_L4_sidepath_manifest.json"
        temp_path = error_path.with_name(f".{error_path.name}.{os.getpid()}.tmp")
        temp_path.write_text(
            json.dumps(
                {
                    "schema_version": "same_level_l0_to_l4_sidepath_manifest_v1",
                    "status": "error",
                    "symbol": args.symbol,
                    "base_level": args.base_level,
                    "reason": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(temp_path, error_path)
        print(f"error_manifest={error_path}")
        raise
    print(json.dumps(bundle["manifest"], ensure_ascii=False, indent=2))
    print(json.dumps(paths, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
