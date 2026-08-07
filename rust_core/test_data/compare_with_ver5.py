"""Compare Rust runner output with Python ver5 on the same CSV data."""
import csv, json, sys
from chan_recursive_engine import compute_level0_from_klines

csv_path = sys.argv[1]
rust_path = sys.argv[2]

# Load CSV rows
with open(csv_path) as f:
    rows = list(csv.DictReader(f))

# Run ver5
level0 = compute_level0_from_klines("TEST", "1M", rows)
ver5_payload = level0.to_dict()
ver5_segs = ver5_payload["data"]["segments"]

# Load Rust output
with open(rust_path) as f:
    rust_data = json.load(f)
rust_segs = rust_data["final_level0"]["data"]["segments"]

print(f"Ver5 segments: {len(ver5_segs)}")
print(f"Rust segments: {len(rust_segs)}")

# Compare segment counts
if len(ver5_segs) != len(rust_segs):
    print(f"SEGMENT COUNT MISMATCH: ver5={len(ver5_segs)} rust={len(rust_segs)}")

# Compare is_sure field by index
diffs = []
for i in range(min(len(ver5_segs), len(rust_segs))):
    vs = ver5_segs[i]
    rs = rust_segs[i]
    fields = ["idx", "is_sure", "dir", "p1", "p2"]
    for f in fields:
        vv = vs.get(f)
        rv = rs.get(f)
        if vv != rv:
            # Round float comparison
            if isinstance(vv, float) and isinstance(rv, float):
                if abs(vv - rv) < 0.01:
                    continue
            diffs.append((i, f, vv, rv))

if diffs:
    print(f"\n{len(diffs)} field differences found:")
    shown = 0
    for i, f, vv, rv in diffs:
        if shown < 30:
            print(f"  seg[{i}].{f}: ver5={vv}  rust={rv}")
        shown += 1
    if shown > 30:
        print(f"  ... and {shown - 30} more")
    
    # Count is_sure diffs specifically
    is_sure_diffs = [(i, vv, rv) for i, f, vv, rv in diffs if f == "is_sure"]
    print(f"\nis_sure differences: {len(is_sure_diffs)}")
    for i, vv, rv in is_sure_diffs[:10]:
        print(f"  seg[{i}]: ver5={vv}  rust={rv}")
else:
    print("\nAll segments match!")
