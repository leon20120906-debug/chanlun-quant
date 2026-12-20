from __future__ import annotations

import csv
import json
import os
import subprocess
from pathlib import Path

_ORIG_SUBPROCESS_RUN = subprocess.run
_MINGW_BIN = Path(r"C:\msys64\mingw64\bin")
if os.name == "nt" and _MINGW_BIN.is_dir() and hasattr(os, "add_dll_directory"):
    try:
        _MINGW_DLL_HANDLE = os.add_dll_directory(str(_MINGW_BIN))
    except OSError:
        _MINGW_DLL_HANDLE = None

try:
    import chan_py as _chan_py
except Exception:
    _chan_py = None

def _rust_freq_from_base_level(base_level: str) -> str:
    key = str(base_level or "").strip().upper()
    return {
        "1M": "1m", "5M": "5m", "15M": "15m", "30M": "30m",
        "60M": "1h", "1H": "1h", "4H": "4h", "1D": "1d",
    }.get(key, key.lower())

def run_rust_l0(
    klines: list[dict],
    csv_path: Path,
    rust_bin: str,
    base_level: str = "1M",
    timeout_seconds: int = 300,
    *,
    reconcile_stale_segments: bool = False,
) -> dict:
    freq = _rust_freq_from_base_level(base_level)
    if (
        _chan_py is not None
        and hasattr(_chan_py, "run_l0_snapshot_json")
        and os.environ.get("CHAN_DISABLE_PYO3_L0") != "1"
        and subprocess.run is _ORIG_SUBPROCESS_RUN
        and Path(rust_bin).name.lower() in {"seg_runner", "seg_runner.exe"}
        and Path(rust_bin).is_file()
    ):
        compact_rows = [
            (
                str(r.get("time", 0)),
                float(r.get("open", 0)),
                float(r.get("high", 0)),
                float(r.get("low", 0)),
                float(r.get("close", 0)),
                float(r.get("volume", 0) or 0.0),
            )
            for r in klines
        ]
        raw_json = _chan_py.run_l0_snapshot_json(
            json.dumps(compact_rows, separators=(",", ":")),
            freq,
            bool(reconcile_stale_segments),
        )
        return json.loads(raw_json)

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["time", "open", "high", "low", "close", "volume"])
        w.writeheader()
        for r in klines:
            w.writerow({k: r.get(k, 0) for k in ["time", "open", "high", "low", "close", "volume"]})

    rust_out = csv_path.parent / f"_{csv_path.stem}_l0.json"
    command = [
        rust_bin,
        "-o",
        str(rust_out),
        "--freq",
        freq,
    ]
    if reconcile_stale_segments:
        command.append("--reconcile-stale-segments")
    command.extend(["csv", "-f", str(csv_path)])
    try:
        subprocess.run(
            command,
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
