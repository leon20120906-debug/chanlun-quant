import sys, json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()
import chan_py

# Generate bars that WILL form strokes
klines = []
price = 100.0
for i in range(60):
    t = f"2024-01-02 09:{i//60:02d}:{i%60:02d}"
    if i < 15:
        price += 0.8
    elif i < 30:
        price -= 0.6
    elif i < 45:
        price += 0.4
    else:
        price -= 0.3
    o, c = price - 0.2, price + 0.2
    h, l = price + 0.5, price - 0.5
    klines.append({"time": t, "open": round(o,2), "high": round(h,2), "low": round(l,2), "close": round(c,2), "volume": 1000.0})

result = json.loads(chan_py.compute_level0(json.dumps(klines)))
print(f"KLUs: {len(result['klus'])}")
print(f"Bis:  {len(result['bis'])}")
for bi in result['bis']:
    d = "UP" if "Up" in str(bi['direction']) else "DOWN"
    print(f"  Bi[{bi['idx']}]: {d} sure={bi['is_sure']} klc=[{bi['begin_klc_idx']}-{bi['end_klc_idx']}]")
print(f"Segs: {len(result['segs'])}")
for seg in result['segs']:
    print(f"  Seg[{seg['id']}]: {seg['dir']} sure={seg['is_sure']} bi_indices={seg['element_list']}")
