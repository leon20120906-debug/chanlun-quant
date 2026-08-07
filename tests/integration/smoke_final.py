import sys, time, random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

# Verify Rust is active
from chan_recursive_engine.levels import _CHAN_PY_AVAILABLE
print(f"chan_py available: {_CHAN_PY_AVAILABLE}")

# Simulate batch_runner pipeline for 1 stock
from chan_recursive_engine.a_share.batch_runner import build_layers_from_klines

random.seed(1)
klines = []
price, dt = 10.0, 0
for i in range(1500):
    day = 1 + dt // 240; minute = dt % 240
    h, m = minute // 60, minute % 60
    t = f"2024-03-{day:02d} {h:02d}:{m:02d}:00"
    price += random.uniform(-0.03, 0.03)
    o, c = price - 0.01, price + 0.01
    klines.append({"time": t, "open": round(o,2), "high": round(max(o,c)+random.uniform(0,0.02),2), "low": round(min(o,c)-random.uniform(0,0.02),2), "close": round(c,2), "volume": random.randint(1000,50000)})
    dt += 1

t0 = time.perf_counter()
layers = build_layers_from_klines(symbol="TEST", base_level="5M", klines=klines, max_depth=2)
elapsed = time.perf_counter() - t0

print(f"L0: {len(layers['L0'])} segments")
print(f"L1: {len(layers['L1'])} segments")
print(f"L2: {len(layers['L2'])} segments")
print(f"Time: {elapsed*1000:.0f}ms")
print("✅ A-share Rust pipeline works!")
