"""
1-minute periodic sync: Rust L0 → Python L1/L2 → MT5 files.
Replaces the full Python L0 computation with Rust seg_runner.
"""
import csv, json, os, subprocess, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# === CONFIG ===
SYMBOL = "EURUSD"
BASE_LEVEL = "1M"
RUST_BIN = "target/release/seg_runner.exe"
DATA_DIR = Path("data/mt5_sync")
MT5_DIR = Path("mt5_files")
KLINES_FILE = DATA_DIR / f"{SYMBOL}_{BASE_LEVEL}_klines.csv"
RUST_OUT = DATA_DIR / f"{SYMBOL}_L0.json"
FINAL_OUT = DATA_DIR / f"{SYMBOL}_final.json"
MT5_OUT_L0 = MT5_DIR / f"{SYMBOL}_L0.json"
MT5_OUT_L1 = MT5_DIR / f"{SYMBOL}_L1.json"
MT5_OUT_L2 = MT5_DIR / f"{SYMBOL}_L2.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
MT5_DIR.mkdir(parents=True, exist_ok=True)


def fmt_time(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def fetch_mt5_bars(symbol: str, start: datetime, end: datetime) -> list[dict]:
    """Fetch 1M bars from MT5. Replace with your actual MT5 fetch."""
    try:
        import MetaTrader5 as mt5
        if not mt5.initialize():
            raise RuntimeError("MT5 init failed")
        rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M1, start, end)
        mt5.shutdown()
        if rates is None:
            return []
        return [
            {
                "time": fmt_time(datetime.fromtimestamp(r[0])),
                "open": float(r[1]), "high": float(r[2]),
                "low": float(r[3]), "close": float(r[4]),
                "volume": float(r[5]),
            }
            for r in rates
        ]
    except ImportError:
        # Fallback: use yfinance for testing
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        df = ticker.history(start=start, end=end, interval="1m")
        return [
            {
                "time": str(ts),
                "open": float(row["Open"]), "high": float(row["High"]),
                "low": float(row["Low"]), "close": float(row["Close"]),
                "volume": float(row["Volume"]),
            }
            for ts, row in df.iterrows()
        ]


def load_existing_klines() -> list[dict]:
    """Load accumulated klines from CSV, or return empty."""
    if not KLINES_FILE.exists():
        return []
    with open(KLINES_FILE, newline="") as f:
        return list(csv.DictReader(f))


def save_klines(rows: list[dict]) -> None:
    """Save klines to CSV."""
    with open(KLINES_FILE, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["time", "open", "high", "low", "close", "volume"])
        w.writeheader()
        w.writerows(rows)


def append_klines(existing: list[dict], new_rows: list[dict]) -> list[dict]:
    """Append new rows, dedup by time."""
    seen = {r["time"] for r in existing}
    added = 0
    for r in new_rows:
        if r["time"] not in seen:
            existing.append(r)
            seen.add(r["time"])
            added += 1
    print(f"  Appended {added} new bars (total: {len(existing)})")
    return existing


def run_rust_l0() -> dict:
    """Run Rust seg_runner, return L0 segments."""
    tmp_out = DATA_DIR / "_tmp_rust.json"
    cmd = [RUST_BIN, "-o", str(tmp_out), "csv", "-f", str(KLINES_FILE)]
    subprocess.run(cmd, check=True, capture_output=True)
    with open(tmp_out) as f:
        return json.load(f)


def run_python_l1l2(segments: list[dict]) -> dict:
    """Run Python alternating_group_flow on L0 segments."""
    from chan_recursive_engine.pipeline.alternating_group_flow import (
        run_alternating_group_flow_from_l0_segments,
    )
    flow = run_alternating_group_flow_from_l0_segments(
        source_segments=segments,
        enable_recursive_refinement=True,
        recursive_payload={
            "info": {"symbol": SYMBOL, "base_level": BASE_LEVEL, "max_depth": 2},
            "layers": [],
        },
    )
    l1 = flow["l1_projection"]["final_l1_segments"]
    l2 = flow["l2_projection"]["final_l2_segments"]
    return {
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "updated_at": fmt_time(datetime.now()),
        "bar_count": len(segments),
        "levels": {
            "L0": {"count": len(segments), "segments": segments},
            "L1": {"count": len(l1), "segments": l1},
            "L2": {"count": len(l2), "segments": l2},
        },
    }


def write_mt5_files(output: dict) -> None:
    """Write L0/L1/L2 segments to MT5 Files directory."""
    for level in ["L0", "L1", "L2"]:
        segs = output["levels"][level]["segments"]
        path = {
            "L0": MT5_OUT_L0, "L1": MT5_OUT_L1, "L2": MT5_OUT_L2
        }[level]
        with open(path, "w") as f:
            json.dump(segs, f, indent=2)


def main():
    print(f"[{fmt_time(datetime.now())}] Starting 1-min sync for {SYMBOL}")

    # 1. Load existing klines
    existing = load_existing_klines()
    last_time = None
    if existing:
        last_time = existing[-1]["time"]
        print(f"  Loaded {len(existing)} cached bars, last at {last_time}")

    # 2. Fetch new bars from MT5
    start = datetime.now() - timedelta(days=2) if not last_time else \
        datetime.strptime(last_time, "%Y-%m-%d %H:%M:%S") + timedelta(minutes=1)
    end = datetime.now()
    new_rows = fetch_mt5_bars(SYMBOL, start, end)

    # 3. Append and save
    all_rows = append_klines(existing, new_rows)
    save_klines(all_rows)

    # 4. Rust L0
    t0 = time.perf_counter()
    rust_data = run_rust_l0()
    l0_time = (time.perf_counter() - t0) * 1000
    segments = rust_data["segments"]
    print(f"  Rust L0: {len(segments)} segments in {l0_time:.0f}ms")

    # 5. Python L1/L2
    t1 = time.perf_counter()
    final = run_python_l1l2(segments)
    l1l2_time = (time.perf_counter() - t1) * 1000
    print(f"  Python L1/L2: L1={final['levels']['L1']['count']} L2={final['levels']['L2']['count']} in {l1l2_time:.0f}ms")

    # 6. Save outputs
    with open(FINAL_OUT, "w") as f:
        json.dump(final, f, indent=2, ensure_ascii=False)
    write_mt5_files(final)
    print(f"  Total: {l0_time + l1l2_time:.0f}ms → {FINAL_OUT}")
    print()


if __name__ == "__main__":
    main()
