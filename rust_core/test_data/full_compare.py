"""
Full end-to-end comparison: Rust L0 → Python L1/L2 vs Python ver5 L0 → L1/L2.
Compares L0 segments, L1 segments, L2 segments, and measures speed.
"""
import csv, json, subprocess, sys, time, statistics, os
from pathlib import Path
from chan_recursive_engine.pipeline.alternating_group_flow import run_alternating_group_flow_from_l0_segments


def run_rust(csv_path: str, rust_bin: str) -> dict:
    """Run Rust seg_runner and return the segments."""
    out = Path(csv_path).parent / "rust_fullflow.json"
    cmd = [rust_bin, "-o", str(out), "csv", "-f", csv_path]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(out) as f:
        return json.load(f)


def run_python_l0(csv_path: str) -> dict:
    """Run Python ver5 compute_level0_from_klines and return the segments."""
    from chan_recursive_engine import compute_level0_from_klines
    with open(csv_path) as f:
        rows = list(csv.DictReader(f))
    level0 = compute_level0_from_klines("TEST", "1M", rows)
    payload = level0.data.to_dict()
    # payload is {segments: [...], zs: [...], bsps: [...], meta: {...}}
    segs = payload["segments"]
    return {"bar_count": len(rows), "segment_count": len(segs), "segments": segs}


def run_l1_l2(segments: list[dict]) -> dict:
    """Run alternating_group_flow on segments, return L1/L2 projections."""
    flow = run_alternating_group_flow_from_l0_segments(
        source_segments=segments,
        enable_recursive_refinement=True,
        recursive_payload={
            "info": {"symbol": "TEST", "base_level": "1M", "max_depth": 2},
            "layers": [],
        },
    )
    return flow


def compare_segments(name: str, a: list[dict], b: list[dict]):
    """Compare two segment lists field by field."""
    if len(a) != len(b):
        print(f"  {name}: COUNT MISMATCH py={len(a)} rust={len(b)}")
        return False
    diffs = 0
    for i in range(len(a)):
        for k in ["idx", "is_sure", "dir", "p1", "p2", "high", "low"]:
            av = a[i].get(k)
            bv = b[i].get(k)
            if isinstance(av, float) and isinstance(bv, float):
                if abs(av - bv) > 0.01:
                    diffs += 1
                    if diffs <= 3:
                        print(f"    seg[{i}].{k}: py={av:.4f} rust={bv:.4f}")
            elif av != bv:
                diffs += 1
                if diffs <= 3:
                    print(f"    seg[{i}].{k}: py={av} rust={bv}")
    if diffs == 0:
        print(f"  {name}: {len(a)} segments — ALL MATCH ✓")
        return True
    else:
        print(f"  {name}: {diffs} differences ✗")
        return False


def main():
    csv_path = sys.argv[1] if len(sys.argv) > 1 else "test_data/test_50k.csv"
    rust_bin = sys.argv[2] if len(sys.argv) > 2 else "target/release/seg_runner.exe"

    print(f"Data: {csv_path}")
    print()

    # ── Benchmark Rust ──
    rust_times = []
    for i in range(3):
        start = time.perf_counter()
        rust_data = run_rust(csv_path, rust_bin)
        rust_times.append(time.perf_counter() - start)
    rust_median = statistics.median(rust_times)
    rust_segs = rust_data["segments"]
    print(f"Rust L0: {len(rust_segs)} segments, median={rust_median*1000:.1f}ms")

    # ── Benchmark Python L0 ──
    py_times = []
    for i in range(3):
        start = time.perf_counter()
        py_data = run_python_l0(csv_path)
        py_times.append(time.perf_counter() - start)
    py_median = statistics.median(py_times)
    py_segs = py_data["segments"]
    print(f"Python L0: {len(py_segs)} segments, median={py_median*1000:.1f}ms")

    # ── Compare L0 ──
    print("\n── L0 Segment Comparison ──")
    compare_segments("L0", py_segs, rust_segs)

    # ── Run L1/L2 on both ──
    print("\n── L1/L2 Full Pipeline ──")
    py_flow = run_l1_l2(py_segs)
    rust_flow = run_l1_l2(rust_segs)

    # ── Compare L1 ──
    py_l1 = py_flow.get("l1_projection", {}).get("final_l1_segments", [])
    rust_l1 = rust_flow.get("l1_projection", {}).get("final_l1_segments", [])
    compare_segments("L1", py_l1, rust_l1)

    # ── Compare L2 ──
    py_l2 = py_flow.get("l2_projection", {}).get("final_l2_segments", [])
    rust_l2 = rust_flow.get("l2_projection", {}).get("final_l2_segments", [])
    compare_segments("L2", py_l2, rust_l2)

    # ── Summary ──
    speedup = py_median / rust_median if rust_median > 0 else 0
    print(f"\n{'='*50}")
    print(f"Speed: Python {py_median*1000:.1f}ms → Rust {rust_median*1000:.1f}ms ({speedup:.1f}x faster)")
    print(f"L0+L1+L2 total (Rust+Python): {rust_median*1000:.1f}ms + L1/L2 overhead")


if __name__ == "__main__":
    main()
