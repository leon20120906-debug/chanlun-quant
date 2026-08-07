from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Compare additive side-path L1/L2 outputs with current main-flow JSON."""


import argparse
import json
from pathlib import Path

from _paths import add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_shadow_compare import compare_sidepath_to_main  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sidepath-full", type=Path, required=True)
    parser.add_argument("--main-l1", type=Path, required=True)
    parser.add_argument("--main-l2", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    args = parser.parse_args()
    side = json.loads(args.sidepath_full.read_text(encoding="utf-8"))
    main_l1 = json.loads(args.main_l1.read_text(encoding="utf-8")).get("segments") or []
    main_l2 = json.loads(args.main_l2.read_text(encoding="utf-8")).get("segments") or []
    report = compare_sidepath_to_main(side, main_levels={"L1": main_l1, "L2": main_l2})
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in report["comparisons"]:
        print(
            f"{row['level']}: side={row['sidepath_count']} main={row['main_count']} "
            f"exact={row['exact_segment_match_count']} turn_match={row['matched_turning_endpoint_count']}"
        )
    print(f"report={args.output_json}")


if __name__ == "__main__":
    main()
