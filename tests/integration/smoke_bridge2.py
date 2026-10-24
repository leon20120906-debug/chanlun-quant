import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

import json
import chan_py

# Generate 30 bars with trend price action to trigger Bi/Seg detection
klines = []
price = 100.0
for i in range(30):
    t = f"2024-01-01 09:{i:02d}:00"
    if i < 10:
        price += 0.5  # uptrend
        o, c = price - 0.3, price + 0.2
        h, l = price + 0.5, price - 0.1
    elif i < 18:
        price -= 0.4  # downtrend
        o, c = price + 0.2, price - 0.3
        h, l = price + 0.3, price - 0.5
    else:
        price += 0.3  # uptrend again
        o, c = price - 0.2, price + 0.3
        h, l = price + 0.4, price - 0.2
    klines.append({"time": t, "open": round(o,2), "high": round(h,2), "low": round(l,2), "close": round(c,2), "volume": 1000})

result = json.loads(chan_py.compute_level0(json.dumps(klines)))
print(f"KLUs: {len(result['klus'])}, KLCs: {len(result['klcs'])}, Bis: {len(result['bis'])}, Segs: {len(result['segs'])}")
for bi in result['bis']:
    bi_dir = "UP" if "Up" in str(bi['direction']) else "DOWN"
    print(f"  Bi[{bi['idx']}]: {bi_dir}, sure={bi['is_sure']}, klc=[{bi['begin_klc_idx']}-{bi['end_klc_idx']}]")
for seg in result['segs'][:3]:
    print(f"  Seg[{seg['id']}]: {seg['dir']}, sure={seg['is_sure']}, elems={len(seg['element_list'])}")
