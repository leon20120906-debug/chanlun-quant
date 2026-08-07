import sys, json, time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()
import chan_py
from chan_recursive_engine.a_share.batch_runner import build_layers_from_klines

# Generate realistic 5M klines (200 bars, simulating ~2 weeks of data)
klines = []
price = 10.0
import random; random.seed(42)
for i in range(200):
    t = f"2024-03-{1+i//48:02d} {(i%48)//2:02d}:{(i%2)*30:02d}:00"
    change = random.uniform(-0.05, 0.05)
    price += change
    o, c = price - 0.02, price + 0.02
    h = max(o, c) + random.uniform(0, 0.03)
    l = min(o, c) - random.uniform(0, 0.03)
    klines.append({"time": t, "open": round(o,2), "high": round(h,2), "low": round(l,2), "close": round(c,2), "volume": random.randint(1000, 10000)})

# Test Rust path
t0 = time.perf_counter()
for _ in range(5):
    layers = build_layers_from_klines(symbol="TEST", base_level="5M", klines=klines)
t_rust = (time.perf_counter() - t0) / 5

# Test Python path  
sys.modules.pop('chan_py', None)  # force Python fallback
import chan_recursive_engine.levels as lv
lv._CHAN_PY_AVAILABLE = False

t0 = time.perf_counter()
for _ in range(3):
    layers_py = build_layers_from_klines(symbol="TEST", base_level="5M", klines=klines)
t_py = (time.perf_counter() - t0) / 3

print(f"L0 segs: {len(layers['L0'])}")
print(f"L1 segs: {len(layers['L1'])}")
print(f"L2 segs: {len(layers['L2'])}")
print(f"Rust avg: {t_rust*1000:.0f}ms")
print(f"Python avg: {t_py*1000:.0f}ms")
print(f"Speedup: {t_py/t_rust:.1f}x")
