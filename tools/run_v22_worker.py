"""Run one disjoint subset of the V22 full-history inputs."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tools.run_v22_full_18 as batch  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", type=int, required=True)
    parser.add_argument("--groups", type=int, default=3)
    args = parser.parse_args()
    if args.groups < 1 or not 0 <= args.group < args.groups:
        parser.error('group must be between 0 and groups-1')
    inputs = sorted(batch.INPUT_ROOT.glob("*/input.json"), key=lambda path: path.parent.name)
    revision = batch.sidepath_algorithm_revision()
    selected = [path for index, path in enumerate(inputs) if index % args.groups == args.group]
    for path in selected:
        try:
            batch.run_one(path, revision)
        except Exception as exc:
            print(f"worker failure {path}: {type(exc).__name__}: {exc}", flush=True)
            raise


if __name__ == "__main__":
    main()
