import sys, time, random, json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

# 2000 bars of 5M data
random.seed(42)
klines = []
price = 10.0
for i in range(2000):
    t = f"2024-{1+i//240:02d}-{1+(i//8)%30:02d} {i%8:02d}:{(i*7)%60:02d}:00"
    price += random.uniform(-0.03, 0.03)
    o, c = price - 0.01, price + 0.01
    h = max(o, c) + random.uniform(0, 0.02)
    l = min(o, c) - random.uniform(0, 0.02)
    klines.append({"time": t, "open": round(o,2), "high": round(h,2), "low": round(l,2), "close": round(c,2), "volume": random.randint(1000, 50000)})

# --- RUST PATH ---
import chan_py
from chan_recursive_engine.levels import compute_level0_from_klines_rust as rust_l0
from chan_recursive_engine.levels import compute_level0_from_klines

t0 = time.perf_counter()
for _ in range(5):
    rust_result = compute_level0_from_klines(symbol="TEST", base_level="5M", klines=klines, use_rust=True)
t_rust = (time.perf_counter() - t0) / 5

rust_segs = rust_result.data.all_segments()
print(f"RUST:  {len(rust_segs)} segs, {len(rust_result.data.all_zs())} ZS, {t_rust*1000:.0f}ms avg")

# --- PYTHON PATH ---
t0 = time.perf_counter()
for _ in range(3):
    py_result = compute_level0_from_klines(symbol="TEST", base_level="5M", klines=klines, use_rust=False)
t_py = (time.perf_counter() - t0) / 3

py_segs = py_result.data.all_segments()
print(f"PYTHON: {len(py_segs)} segs, {len(py_result.data.all_zs())} ZS, {t_py*1000:.0f}ms avg")
print(f"SPEEDUP: {t_py/t_rust:.1f}x")
print(f"Engine: {rust_result.data.meta.get('engine', 'python')}")
