from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path
from typing import Any, Mapping, cast

def _rust_freq_from_base_level(base_level: str) -> str:
    key = str(base_level or "").strip().upper()
    return {
        "1M": "1m", "5M": "5m", "15M": "15m", "30M": "30m",
        "60M": "1h", "1H": "1h", "4H": "4h", "1D": "1d",
    }.get(key, key.lower())

def run_rust_l0(klines: list[dict], csv_path: Path, rust_bin: str, base_level: str = "1M", timeout_seconds: int = 300) -> dict:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["time", "open", "high", "low", "close", "volume"])
        w.writeheader()
        for r in klines:
            w.writerow({k: r.get(k, 0) for k in ["time", "open", "high", "low", "close", "volume"]})

    rust_out = csv_path.parent / f"_{csv_path.stem}_l0.json"
    try:
        subprocess.run(
            [rust_bin, "-o", str(rust_out), "--freq", _rust_freq_from_base_level(base_level), "csv", "-f", str(csv_path)],
            check=True, capture_output=True, timeout=max(1, int(timeout_seconds)),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Rust L0 timed out after {timeout_seconds}s: {csv_path}") from exc
    with open(rust_out, encoding="utf-8") as f:
        return json.load(f)

def run_cache_filter(
    cache_path: Path, rust_bin: str, work_dir: Path,
    *, since_dt: datetime | None = None, before_dt: datetime | None = None,
    summary_path: Path | None = None, timeout_seconds: int = 30,
) -> list[dict]:
    """Call Rust cache_filter binary: read combined_klines.json, filter rows by date.
    Faster than Python json.load + _parse_dt — Rust reads file + filters in one pass."""
    cache_bin = str(Path(rust_bin).parent / "cache_filter.exe")
    work_dir.mkdir(parents=True, exist_ok=True)
    out_path = work_dir / "_filtered_rows.json"
    cmd = [cache_bin, "-i", str(cache_path), "-o", str(out_path)]
    if since_dt is not None:
        cmd.extend(["-s", since_dt.strftime("%Y-%m-%d %H:%M:%S")])
    if before_dt is not None:
        cmd.extend(["-b", before_dt.strftime("%Y-%m-%d %H:%M:%S")])
    if summary_path is not None:
        cmd.extend(["--summary", str(summary_path)])
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=max(1, int(timeout_seconds)))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"cache_filter timed out after {timeout_seconds}s") from exc
    with open(out_path, encoding="utf-8") as f:
        return json.load(f)

def run_python_l1l2(segments: list[dict], symbol: str, base_level: str, max_depth: int) -> dict:
    from chan_recursive_engine.pipeline.alternating_group_flow import (
        run_alternating_group_flow_from_l0_segments,
    )
    return run_alternating_group_flow_from_l0_segments(
        source_segments=cast(list[Mapping[str, Any]], [dict(item) for item in segments]),
        ab_min_run_len=1,
        ab_confirm_opposite_len=1,
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
        enable_recursive_refinement=True,
        recursive_payload={
            "info": {"symbol": symbol, "base_level": base_level, "max_depth": max_depth},
            "layers": [],
        },
    )
