"""Quick test of the 1-minute sync pipeline."""
import csv, json, shutil, subprocess, time
from pathlib import Path

DATA_DIR = Path("D:/trading/chan.py_ver8/rust_core/test_data/sync_test")
DATA_DIR.mkdir(exist_ok=True)
RUST_BIN = "D:/trading/chan.py_ver8/rust_core/target/release/seg_runner.exe"

# Simulate accumulated klines (50k test data)
klines_file = DATA_DIR / "EURUSD_1M_klines.csv"
shutil.copy(
    "D:/trading/chan.py_ver8/rust_core/test_data/test_50k.csv",
    str(klines_file),
)

# 1. Rust L0 (the heavy part)
t0 = time.perf_counter()
tmp = DATA_DIR / "_tmp.json"
subprocess.run([RUST_BIN, "-o", str(tmp), "csv", "-f", str(klines_file)], check=True, capture_output=True)
l0_time = (time.perf_counter() - t0) * 1000
with open(tmp) as f:
    rust = json.load(f)
print(f"Rust L0:    {rust['segment_count']} segments in {l0_time:.0f}ms")

# 2. Python L1/L2 (lightweight)
from chan_recursive_engine.pipeline.alternating_group_flow import (
    run_alternating_group_flow_from_l0_segments,
)
t1 = time.perf_counter()
flow = run_alternating_group_flow_from_l0_segments(
    source_segments=rust["segments"],
    enable_recursive_refinement=True,
    recursive_payload={
        "info": {"symbol": "EURUSD", "base_level": "1M", "max_depth": 2},
        "layers": [],
    },
)
l1l2_time = (time.perf_counter() - t1) * 1000
l1 = flow["l1_projection"]["final_l1_segments"]
l2 = flow["l2_projection"]["final_l2_segments"]
print(f"Python L1/L2: L1={len(l1)} L2={len(l2)} in {l1l2_time:.0f}ms")
print(f"Total:        {l0_time + l1l2_time:.0f}ms")

# 3. Write final combined output
final_out = DATA_DIR / "EURUSD_final.json"
final = {
    "symbol": "EURUSD",
    "base_level": "1M",
    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "levels": {
        "L0": {"count": rust["segment_count"], "segments": rust["segments"]},
        "L1": {"count": len(l1), "segments": l1},
        "L2": {"count": len(l2), "segments": l2},
    },
}
with open(final_out, "w") as f:
    json.dump(final, f, indent=2, ensure_ascii=False)
print(f"Output:      {final_out}")
