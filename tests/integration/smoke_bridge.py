import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

import json
import chan_py

klines = [
    {"time": "2024-01-01 09:30:00", "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 1000},
    {"time": "2024-01-01 09:31:00", "open": 1.05, "high": 1.2, "low": 1.0, "close": 1.15, "volume": 2000},
    {"time": "2024-01-01 09:32:00", "open": 1.15, "high": 1.3, "low": 1.1, "close": 1.25, "volume": 1500},
    {"time": "2024-01-01 09:33:00", "open": 1.25, "high": 1.4, "low": 1.2, "close": 1.35, "volume": 1800},
    {"time": "2024-01-01 09:34:00", "open": 1.35, "high": 1.5, "low": 1.3, "close": 1.1, "volume": 2500},
    {"time": "2024-01-01 09:35:00", "open": 1.1, "high": 1.2, "low": 0.9, "close": 0.95, "volume": 3000},
]

klines_json = json.dumps(klines)
result_json = chan_py.compute_level0(klines_json)
result = json.loads(result_json)

print(f"KLUs: {len(result['klus'])}")
print(f"KLCs: {len(result['klcs'])}")
print(f"Bis:  {len(result['bis'])}")
print(f"Segs: {len(result['segs'])}")

if result['bis']:
    for bi in result['bis']:
        print(f"  Bi[{bi['idx']}]: dir={bi['direction']}, sure={bi['is_sure']}, begin_klc={bi['begin_klc_idx']}, end_klc={bi['end_klc_idx']}")

if result['segs']:
    for seg in result['segs']:
        print(f"  Seg[{seg['id']}]: dir={seg['dir']}, sure={seg['is_sure']}, elements={len(seg['element_list'])}")

print("\n✅ Rust-Python bridge working!")
