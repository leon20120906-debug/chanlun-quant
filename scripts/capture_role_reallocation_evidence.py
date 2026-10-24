"""Capture offline role evidence for the role-allocation rule change."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "delivery/src"))
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2, _l0_v2_hard_structure_violations,
)
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION


def synthetic_cases():
    specs = {
        "entry_9_to_7": [0,10,4,9,4,9,4,9,4,9,4,12],
        "entry_contains_nine": [0,10] + [4 if i % 2 == 0 else 9 for i in range(2,19)] + [12],
        "middle_9_to_7": [0,10,4,9,5,15,12,14,12,14,12,14,12,14,12,18],
        "middle_contains_nine": [0,10,4,9,5,15] + [12 if i % 2 == 0 else 14 for i in range(6,23)] + [18],
    }
    result = []
    for name, pts in specs.items():
        rows = [dict(idx=i+1,p1=a,p2=b,low=min(a,b),high=max(a,b),
                     direction="up" if b>a else "down",is_sure=True)
                for i,(a,b) in enumerate(zip(pts,pts[1:]))]
        by = {r["idx"]:r for r in rows}
        result.append({"name":name,"rows":rows,
                       "role_payload":_detect_complete_walk_internal_centers_v2(rows,policy="ver9"),
                       "failures":_l0_v2_hard_structure_violations({"segment_indices":list(by)},segment_by_idx=by,policy="ver9")})
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--ranges-from", default="var/ver9_initial_center_1000/l0_partition.json")
    ap.add_argument("--baseline-module-dir", help="Use archived parser source for retrospective before evidence")
    args = ap.parse_args()
    global _detect_complete_walk_internal_centers_v2, _l0_v2_hard_structure_violations, RULE_VERSION
    if args.baseline_module_dir:
        folder = ROOT / args.baseline_module_dir
        spec = importlib.util.spec_from_file_location(
            "chan_recursive_engine.pipeline._role_reallocation_baseline",
            folder / "l0_movement_classifier.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _detect_complete_walk_internal_centers_v2 = module._detect_complete_walk_internal_centers_v2
        _l0_v2_hard_structure_violations = module._l0_v2_hard_structure_violations
        tree = ast.parse((folder / "l0_whole_priority.py").read_text(encoding="utf-8"))
        RULE_VERSION = next(ast.literal_eval(node.value) for node in tree.body
                            if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="RULE_VERSION" for t in node.targets))
    path = ROOT / "var/ver9_recent_1000_l0_l1/input_l0.json"
    raw = path.read_bytes()
    rows = json.loads(raw)["segments"]
    partition = json.loads((ROOT / args.ranges_from).read_text(encoding="utf-8"))
    units = partition if isinstance(partition, list) else partition.get("final_units", [])
    ranges = {(int(u["start_seg_idx"]), int(u["end_seg_idx"])) for u in units if u["unit_type"] == "walk"}
    ranges.update((a - 4727, b - 4727) for a, b in [(5307,5325),(5326,5340),(5307,5315)])
    cases = []
    for start, end in sorted(ranges):
        selected = [r for r in rows if start <= r["idx"] <= end]
        by = {r["idx"]: r for r in selected}
        cases.append({
            "global_range": [selected[0]["source_global_idx"], selected[-1]["source_global_idx"]],
            "local_range": [start, end],
            "role_payload": _detect_complete_walk_internal_centers_v2(selected, policy="ver9"),
            "failures": _l0_v2_hard_structure_violations({"segment_indices":list(by)}, segment_by_idx=by, policy="ver9"),
        })
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"source_sha256":hashlib.sha256(raw).hexdigest(),
                                  "rule_version":RULE_VERSION,"cases":cases,
                                  "synthetic_cases":synthetic_cases()}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Captured {len(cases)} fixed ranges: {output}")


if __name__ == "__main__":
    main()
