import sys, time, random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

# Generate 2000 valid 5M bars from March 2024
klines = []
price, dt = 10.0, 0
for i in range(2000):
    day = 1 + dt // 240
    minute = dt % 240
    h, m = minute // 60, minute % 60
    t = f"2024-03-{day:02d} {h:02d}:{m:02d}:00"
    price += random.uniform(-0.03, 0.03)
    o, c = price - 0.01, price + 0.01
    h_p = max(o, c) + random.uniform(0, 0.02)
    l_p = min(o, c) - random.uniform(0, 0.02)
    klines.append({"time": t, "open": round(o,2), "high": round(h_p,2), "low": round(l_p,2), "close": round(c,2), "volume": random.randint(1000, 50000)})
    dt += 1

from chan_recursive_engine.levels import compute_level0_from_klines

random.seed(42)
# RUST
t0 = time.perf_counter()
for _ in range(5):
    rust_result = compute_level0_from_klines(symbol="TEST", base_level="5M", klines=klines, use_rust=True)
t_rust = (time.perf_counter() - t0) / 5
print(f"RUST:  {len(rust_result.data.all_segments())} segs, {t_rust*1000:.0f}ms, engine={rust_result.data.meta.get('engine','?')}")

# PYTHON
t0 = time.perf_counter()
for _ in range(3):
    py_result = compute_level0_from_klines(symbol="TEST", base_level="5M", klines=klines, use_rust=False)
t_py = (time.perf_counter() - t0) / 3
print(f"PYTHON: {len(py_result.data.all_segments())} segs, {t_py*1000:.0f}ms")
print(f"SPEEDUP: {t_py/t_rust:.1f}x")
