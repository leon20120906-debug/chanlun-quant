from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

import argparse
import csv
import json
import os
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from chan_recursive_engine import compute_level0_from_klines
from chan_recursive_engine.pipeline.alternating_group_flow import (
    run_alternating_group_flow_from_l0_segments,
)


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def run_flow_from_segments(symbol: str, base_level: str, segments: list[dict[str, Any]]) -> dict[str, Any]:
    return run_alternating_group_flow_from_l0_segments(
        source_segments=segments,
        enable_recursive_refinement=True,
        recursive_payload={
            "info": {
                "symbol": symbol,
                "base_level": base_level,
                "max_depth": 2,
            },
            "layers": [],
        },
    )


def config_for_profile(profile: str) -> dict[str, Any]:
    if profile == "default":
        return {}
    if profile == "relaxed-seg-bsp":
        return {
            "bs_type-seg": ["1", "1p", "2", "2s", "3a", "3b"],
            "bs1_peak-seg": False,
            "bsp2_follow_1-seg": False,
            "bsp3_follow_1-seg": False,
            "max_bs2_rate-seg": 0.9999,
            "min_zs_cnt-seg": 0,
        }
    raise ValueError(f"unsupported profile: {profile}")


def compact_bsp(item: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "idx",
        "segment_idx",
        "bar_idx",
        "t",
        "p",
        "type",
        "is_buy",
        "is_seg",
        "is_sure",
        "relate_bsp1_segment_idx",
        "relate_bsp1_bar_idx",
        "relate_bsp1_time",
        "relate_bsp1_type",
    )
    return {key: item[key] for key in keys if key in item}


def first_diff(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> dict[str, Any] | None:
    for idx, (lhs, rhs) in enumerate(zip(left, right)):
        if lhs != rhs:
            return {"idx": idx, "left": lhs, "right": rhs}
    if len(left) != len(right):
        return {"idx": min(len(left), len(right)), "left_len": len(left), "right_len": len(right)}
    return None


def build_outputs(
    *,
    output_dir: Path,
    prefix: str,
    level0: dict[str, Any],
    flow: dict[str, Any],
) -> dict[str, Any]:
    l1_projection = dict(flow["l1_projection"])
    l2_projection = dict(flow["l2_projection"])
    bsps = [compact_bsp(item) for item in list(level0["data"]["bsps"])]
    write_json(output_dir / f"{prefix}_L0.json", level0)
    write_json(output_dir / f"{prefix}_L1.json", l1_projection)
    write_json(output_dir / f"{prefix}_L2.json", l2_projection)
    write_json(output_dir / f"{prefix}_bsps.json", bsps)
    return {
        "l0_segment_count": len(level0["data"]["segments"]),
        "l0_zs_count": len(level0["data"]["zs"]),
        "l0_bsp_count": len(bsps),
        "l1_segment_count": len(l1_projection["final_l1_segments"]),
        "l2_segment_count": len(l2_projection["final_l2_segments"]),
        "bsps": bsps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Tencent full-flow comparison for Version 5 and Rust L0")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--symbol", default="0700.HK")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--rust-bin", required=True, type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--profile", choices=["default", "relaxed-seg-bsp"], default="default")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = load_rows(args.input)

    version5_times: list[float] = []
    version5_level0: dict[str, Any] | None = None
    version5_flow: dict[str, Any] | None = None
    for _ in range(args.repeats):
        start = time.perf_counter()
        level0_obj = compute_level0_from_klines(
            args.symbol,
            args.base_level,
            rows,
            config=config_for_profile(args.profile),
        )
        level0_payload = level0_obj.to_dict()
        flow = run_flow_from_segments(args.symbol, args.base_level, list(level0_payload["data"]["segments"]))
        version5_times.append(time.perf_counter() - start)
        version5_level0 = level0_payload
        version5_flow = flow

    rust_times: list[float] = []
    rust_level0: dict[str, Any] | None = None
    rust_flow: dict[str, Any] | None = None
    for idx in range(args.repeats):
        rust_raw_path = args.output_dir / f"rust_runner_raw_{idx}.json"
        start = time.perf_counter()
        command = [
            str(args.rust_bin),
            "--input",
            str(args.input),
            "--output",
            str(rust_raw_path),
        ]
        if args.profile != "default":
            command.extend(["--profile", args.profile])
        subprocess.run(
            command,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=os.environ.copy(),
        )
        rust_payload = json.loads(rust_raw_path.read_text(encoding="utf-8"))
        level0_payload = dict(rust_payload["final_level0"])
        flow = run_flow_from_segments(args.symbol, args.base_level, list(level0_payload["data"]["segments"]))
        rust_times.append(time.perf_counter() - start)
        rust_level0 = level0_payload
        rust_flow = flow

    assert version5_level0 is not None and version5_flow is not None
    assert rust_level0 is not None and rust_flow is not None

    version5_summary = build_outputs(
        output_dir=args.output_dir,
        prefix="version5",
        level0=version5_level0,
        flow=version5_flow,
    )
    rust_summary = build_outputs(
        output_dir=args.output_dir,
        prefix="rust",
        level0=rust_level0,
        flow=rust_flow,
    )
    comparison = {
        "input": str(args.input),
        "symbol": args.symbol,
        "base_level": args.base_level,
        "profile": args.profile,
        "bar_count": len(rows),
        "version5": {
            **{key: value for key, value in version5_summary.items() if key != "bsps"},
            "times_seconds": version5_times,
            "median_seconds": statistics.median(version5_times),
        },
        "rust": {
            **{key: value for key, value in rust_summary.items() if key != "bsps"},
            "times_seconds": rust_times,
            "median_seconds": statistics.median(rust_times),
        },
        "bsp_equal": version5_summary["bsps"] == rust_summary["bsps"],
        "bsp_first_diff": first_diff(version5_summary["bsps"], rust_summary["bsps"]),
        "l0_json_equal": version5_level0 == rust_level0,
        "l1_segments_equal": (
            version5_flow["l1_projection"]["final_l1_segments"]
            == rust_flow["l1_projection"]["final_l1_segments"]
        ),
        "l2_segments_equal": (
            version5_flow["l2_projection"]["final_l2_segments"]
            == rust_flow["l2_projection"]["final_l2_segments"]
        ),
    }
    comparison["speedup"] = comparison["version5"]["median_seconds"] / comparison["rust"]["median_seconds"]
    write_json(args.output_dir / "comparison.json", comparison)


if __name__ == "__main__":
    main()
