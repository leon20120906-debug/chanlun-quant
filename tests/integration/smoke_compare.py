import sys, json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()
import chan_py
from chan_recursive_engine.io.models import KlineRecord
from chan_recursive_engine.levels import compute_level0_from_klines

# 30 bars with clear trend
klines = []
for i in range(30):
    t = f"2024-01-01 09:{i:02d}:00"
    if i < 10:
        o, c = 100.0+i*0.5, 100.0+i*0.5+0.2
        h, l = 100.0+i*0.5+0.5, 100.0+i*0.5-0.2
    elif i < 18:
        o, c = 105.0-(i-10)*0.4, 105.0-(i-10)*0.4-0.2
        h, l = 105.0-(i-10)*0.4+0.3, 105.0-(i-10)*0.4-0.5
    else:
        o, c = 101.8+(i-18)*0.3, 101.8+(i-18)*0.3+0.2
        h, l = 101.8+(i-18)*0.3+0.4, 101.8+(i-18)*0.3-0.1
    rec = KlineRecord(time=t, open=round(o,2), high=round(h,2), low=round(l,2), close=round(c,2), volume=1000)
    klines.append(rec)

# Python path
py_result = compute_level0_from_klines(symbol="TEST", base_level="1M", klines=klines, use_rust=False)
py_segs = py_result.data.all_segments()
print(f"Python: {len(py_segs)} segments, {len(py_result.data.all_zs())} ZS")
for s in py_segs[:3]:
    print(f"  Seg[{s.idx}]: {s.dir} p1={s.p1:.2f} p2={s.p2:.2f} sure={s.is_sure}")

# Rust path
rust_result = compute_level0_from_klines(symbol="TEST", base_level="1M", klines=klines, use_rust=True)
rust_segs = rust_result.data.all_segments()
print(f"Rust:   {len(rust_segs)} segments, {len(rust_result.data.all_zs())} ZS")
for s in rust_segs[:3]:
    print(f"  Seg[{s.idx}]: {s.dir} p1={s.p1:.2f} p2={s.p2:.2f} sure={s.is_sure}")

print(f"Engine: {rust_result.data.meta.get('engine', 'N/A')}")

# Compare
match_count = 0
for ps, rs in zip(py_segs, rust_segs):
    dir_ok = ps.dir == rs.dir
    p1_ok = abs(ps.p1 - rs.p1) < 0.01
    p2_ok = abs(ps.p2 - rs.p2) < 0.01
    if dir_ok and p1_ok and p2_ok:
        match_count += 1

threshold = min(len(py_segs), len(rust_segs)) * 0.7
print(f"Match: {match_count}/{min(len(py_segs), len(rust_segs))}")
print("PASS!" if match_count >= threshold else "NEEDS WORK")
