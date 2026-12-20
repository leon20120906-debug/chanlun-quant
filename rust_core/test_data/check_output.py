import json, sys

with open(sys.argv[1]) as f:
    data = json.load(f)

l0 = data['final_level0']
segs = l0['data']['segments']
sure = sum(1 for s in segs if s.get('is_sure'))
unsure = sum(1 for s in segs if not s.get('is_sure'))

print(f"Total segments: {len(segs)}")
print(f"Sure: {sure}, Unsure: {unsure}")
print(f"ZS count: {len(l0['data']['zs'])}")
print(f"BSP count: {len(l0['data']['bsps'])}")
print()

for s in segs[:5]:
    print(f"  seg[{s['idx']}] sure={s['is_sure']} dir={s['dir']} p1={s['p1']:.2f} p2={s['p2']:.2f}")
print("  ...")
for s in segs[-5:]:
    print(f"  seg[{s['idx']}] sure={s['is_sure']} dir={s['dir']} p1={s['p1']:.2f} p2={s['p2']:.2f}")

# Check segment 1607 if it exists
if len(segs) > 1607:
    s = segs[1607]
    print(f"\nSegment 1607: sure={s['is_sure']} dir={s['dir']} p1={s['p1']:.2f} p2={s['p2']:.2f}")
