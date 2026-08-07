"""
Full ver5-compatible pipeline: fetch data → Rust L0 → Python L1/L2 → ver5 JSON files.
Outputs: L0_full.json, L1_full.json, combined_full.json, segment_provenance.json, manifest.json
"""
import csv, hashlib, json, os, subprocess, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence


# ============================================================
# CONFIG — edit these for your setup
# ============================================================
SYMBOL = "EURUSD"
BASE_LEVEL = "1M"
RUST_BIN = "target/release/seg_runner.exe"
OUTPUT_DIR = Path("output/mt5_sync")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Data window
WINDOW_DAYS = 40
FETCH_CHUNK_DAYS = 7
MAX_DEPTH = 2


# ============================================================
# 1. MT5 DATA FETCH
# ============================================================
import MetaTrader5 as mt5

TIMEFRAME_MAP = {
    "1M": mt5.TIMEFRAME_M1, "5M": mt5.TIMEFRAME_M5,
    "15M": mt5.TIMEFRAME_M15, "30M": mt5.TIMEFRAME_M30,
    "1H": mt5.TIMEFRAME_H1, "4H": mt5.TIMEFRAME_H4,
    "1D": mt5.TIMEFRAME_D1,
}


def _mt5_time(ts: int) -> str:
    """MT5 epoch seconds → 'YYYY-MM-DD HH:MM:SS' (UTC, same as ver5)."""
    return datetime.utcfromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_rates(rates, symbol: str) -> list[dict]:
    """Normalize MT5 rates into standard kline dicts."""
    rows = []
    for raw in rates:
        ts = int(raw["time"])
        vol = float(raw["tick_volume"]) if "tick_volume" in raw.dtype.names else float(raw.get("volume", 0))
        rows.append({
            "time": _mt5_time(ts),
            "open": float(raw["open"]), "high": float(raw["high"]),
            "low": float(raw["low"]), "close": float(raw["close"]),
            "volume": vol, "symbol": str(symbol),
        })
    return rows


def fetch_mt5_klines(symbol: str, base_level: str, start: datetime, end: datetime) -> list[dict]:
    """Fetch klines from MT5 for a single date range."""
    tf = TIMEFRAME_MAP.get(str(base_level).strip().upper())
    if tf is None:
        raise ValueError(f"Unsupported base_level: {base_level}")
    rates = mt5.copy_rates_range(symbol, tf, start, end)
    if rates is None or len(rates) == 0:
        return []
    return _normalize_rates(rates, symbol)


def fetch_full_window(symbol: str, base_level: str, window_days: int, chunk_days: int) -> list[dict]:
    """Fetch full window in chunks, MT5 initialized once, deduplicate by time."""
    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")

    try:
        end = datetime.now()
        start = end - timedelta(days=window_days)
        all_rows = []
        seen = set()
        chunk_start = start
        while chunk_start < end:
            chunk_end = min(chunk_start + timedelta(days=chunk_days), end)
            rows = fetch_mt5_klines(symbol, base_level, chunk_start, chunk_end)
            for r in rows:
                if r["time"] not in seen:
                    all_rows.append(r)
                    seen.add(r["time"])
            print(f"  chunk {chunk_start.date()} → {chunk_end.date()}: {len(rows)} rows")
            chunk_start = chunk_end
            time.sleep(0.5)  # rate limit
    finally:
        mt5.shutdown()

    all_rows.sort(key=lambda r: r["time"])
    return all_rows


# ============================================================
# 2. RUST L0
# ============================================================
def run_rust_l0(klines: list[dict], csv_path: Path) -> dict:
    """Write klines to CSV, run Rust seg_runner, return output."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["time", "open", "high", "low", "close", "volume"])
        w.writeheader()
        for r in klines:
            w.writerow({"time": r["time"], "open": r["open"], "high": r["high"],
                        "low": r["low"], "close": r["close"], "volume": r.get("volume", 0)})

    rust_out = csv_path.parent / "_rust_l0.json"
    cmd = [RUST_BIN, "-o", str(rust_out), "csv", "-f", str(csv_path)]
    subprocess.run(cmd, check=True, capture_output=True)
    with open(rust_out) as f:
        return json.load(f)


# ============================================================
# 3. PYTHON L1/L2
# ============================================================
def run_python_l1l2(segments: list[dict]) -> dict:
    """Run alternating_group_flow, return full flow output."""
    from chan_recursive_engine.pipeline.alternating_group_flow import (
        run_alternating_group_flow_from_l0_segments,
    )
    return run_alternating_group_flow_from_l0_segments(
        source_segments=segments,
        enable_recursive_refinement=True,
        recursive_payload={
            "info": {"symbol": SYMBOL, "base_level": BASE_LEVEL, "max_depth": MAX_DEPTH},
            "layers": [],
        },
    )


# ============================================================
# 4. VER5-COMPATIBLE OUTPUT
# ============================================================
def _format_mt5_time(t: str) -> str:
    """Format time for MT5 display (YYYY.MM.DD HH:MM)."""
    for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"]:
        try:
            return datetime.strptime(str(t)[:19], fmt).strftime("%Y.%m.%d %H:%M")
        except ValueError:
            continue
    return str(t)[:16]


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _build_mt5_display_payload(segments: Sequence[dict], color: str = "red") -> dict:
    """Build ver5-compatible display payload for MT5."""
    display = []
    for i, seg in enumerate(segments, 1):
        display.append({
            "name": f"seg{i}",
            "t1": _format_mt5_time(seg.get("t1", "")),
            "p1": round(float(seg.get("p1", 0)), 8),
            "t2": _format_mt5_time(seg.get("t2", "")),
            "p2": round(float(seg.get("p2", 0)), 8),
            "color": color,
            "is_sure": bool(seg.get("is_sure", True)),
        })
    revision = "sha256:" + hashlib.sha256(_canonical_json(display).encode()).hexdigest()
    return {
        "revision": revision,
        "combined_date": datetime.now().strftime("%Y.%m.%d %H:%M:%S"),
        "segment_count": len(display),
        "segments": display,
    }


def write_ver5_outputs(flow: dict, rust_data: dict, klines: list[dict], output_dir: Path) -> dict:
    """Write all ver5-compatible JSON files."""
    stub = f"{SYMBOL}_{BASE_LEVEL}"
    l0_segs = rust_data["segments"]
    l1_segs = flow["l1_projection"]["final_l1_segments"]
    l2_segs = flow["l2_projection"]["final_l2_segments"]

    # MT5 display payloads
    payloads = {
        "L0_full": _build_mt5_display_payload(l0_segs),
        "L1_full": _build_mt5_display_payload(l1_segs),
        "combined_full": _build_mt5_display_payload(l1_segs),  # combined = L1
    }

    for name, payload in payloads.items():
        path = output_dir / f"{stub}_{name}.json"
        with open(path, "w") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        print(f"  {name}: {path} ({payload['segment_count']} segments)")

    # Segment provenance
    provenance = flow.get("segment_provenance", {})
    prov_path = output_dir / f"{stub}_segment_provenance.json"
    with open(prov_path, "w") as f:
        json.dump(provenance, f, indent=2, ensure_ascii=False)
    print(f"  provenance: {prov_path}")

    # Manifest
    manifest = {
        "flow": "rust_mt5_periodic_sync",
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window_days": WINDOW_DAYS,
        "max_depth": MAX_DEPTH,
        "kline_count": len(klines),
        "segment_counts": {
            "L0": len(l0_segs),
            "L1": len(l1_segs),
            "L2": len(l2_segs),
        },
    }
    manifest_path = output_dir / f"{stub}_manifest.json"
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"  manifest: {manifest_path}")

    return payloads


# ============================================================
# MAIN
# ============================================================
def main():
    print(f"=== {SYMBOL} {BASE_LEVEL} — Full Sync ===")
    print()

    # 1. Fetch data
    print("1. Fetching klines...")
    t0 = time.perf_counter()
    klines = fetch_full_window(SYMBOL, BASE_LEVEL, WINDOW_DAYS, FETCH_CHUNK_DAYS)
    fetch_time = time.perf_counter() - t0
    print(f"   Total: {len(klines)} bars in {fetch_time:.1f}s")

    if not klines:
        print("   No data fetched, aborting.")
        return

    # 2. Rust L0
    print("\n2. Rust L0...")
    t1 = time.perf_counter()
    csv_path = OUTPUT_DIR / f"{SYMBOL}_klines.csv"
    rust_data = run_rust_l0(klines, csv_path)
    l0_time = time.perf_counter() - t1
    print(f"   {rust_data['segment_count']} segments in {l0_time*1000:.0f}ms")

    # 3. Python L1/L2
    print("\n3. Python L1/L2...")
    t2 = time.perf_counter()
    flow = run_python_l1l2(rust_data["segments"])
    l1l2_time = time.perf_counter() - t2
    l1_count = len(flow["l1_projection"]["final_l1_segments"])
    l2_count = len(flow["l2_projection"]["final_l2_segments"])
    print(f"   L1={l1_count} L2={l2_count} in {l1l2_time*1000:.0f}ms")

    # 4. Write ver5 outputs
    print("\n4. Writing ver5 outputs...")
    write_ver5_outputs(flow, rust_data, klines, OUTPUT_DIR)

    total = time.perf_counter() - t0
    print(f"\nDone in {total:.1f}s total")


if __name__ == "__main__":
    main()
