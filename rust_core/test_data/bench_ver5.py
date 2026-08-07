"""Benchmark Python ver5 L0 computation."""
import csv, json, sys, time
from chan_recursive_engine import compute_level0_from_klines

csv_path = sys.argv[1]
out_path = sys.argv[2]
repeats = int(sys.argv[3]) if len(sys.argv) > 3 else 3

with open(csv_path) as f:
    rows = list(csv.DictReader(f))

times = []
for i in range(repeats):
    start = time.perf_counter()
    level0 = compute_level0_from_klines("0700.HK", "1M", rows)
    elapsed = time.perf_counter() - start
    times.append(elapsed)
    print(f"Python run {i}: {elapsed:.3f}s")

    if i == repeats - 1:
        payload = level0.to_dict()
        segs = payload["data"]["segments"]
        with open(out_path, "w") as f:
            json.dump({
                "bar_count": len(rows),
                "segment_count": len(segs),
                "segments": [{k: s[k] for k in ("idx","begin_idx","end_idx","t1","t2","p1","p2","high","low","dir","is_sure")} for s in segs]
            }, f, indent=2)

avg = sum(times) / len(times)
print(f"Python avg: {avg:.3f}s")
print(f"Rust speedup: {avg / 0.018:.1f}x")
