"""Saved-input V22 comparison. No MT5 writes or market-data calls."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "delivery/src")
    parser.add_argument("--input", type=Path, default=ROOT / "delivery/tests/fixtures/ver9_xauusd_l0.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--consistency", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))
    os.environ["CHAN_L0_RULESET"] = "ver9"
    os.environ["CHAN_L0_ENDPOINT_POLICY"] = "legacy_compatible"
    from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome
    from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle
    from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION

    data = json.loads(args.input.read_text(encoding="utf-8"))
    rows = data["segments"]
    if args.limit:
        rows = rows[:args.limit]
    kwargs = dict(symbol=data.get("symbol", "XAUUSD"), base_level=data.get("base_level", "1M"))
    started = time.perf_counter()
    print(f"START {RULE_VERSION} rows={len(rows)}", flush=True)
    outcome = build_authoritative_sidepath_outcome(rows, force_full=True, **kwargs)
    bundle = outcome["bundle"]
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    write(args.output / "bundle.json", bundle)
    write(args.output / "contract.json", contract)
    summary = {
        "rule_version": RULE_VERSION,
        "algorithm_revision": outcome["algorithm_revision"],
        "input": str(args.input),
        "input_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
        "input_count": len(rows),
        "level_counts": {k: len(v["segments"]) for k, v in bundle["levels"].items()},
        "contract_passed": contract["passed"],
        "contract_error_count": len(contract.get("errors", [])),
        "formal_levels": {},
    }
    ctx = bundle["manifest"]["coordinate_context"]["formal"]["levels"]
    runs = {r["level"]: r for r in bundle["manifest"]["level_runs"]}
    for level in ("L0", "L1", "L2", "L3"):
        units = ctx[level]["final_units"]
        source = bundle["levels"][level]["segments"]
        coverage = [i for u in units for i in u["segment_indices"]]
        summary["formal_levels"][level] = {
            "audit_failures": runs[level].get("fallback_after", {}).get("fail_count"),
            "coverage_exact_once": coverage == [r["idx"] for r in source] and len(coverage) == len(set(coverage)),
            "nonwalks": [{k: u.get(k) for k in ("unit_type", "segment_indices")} for u in units if u["unit_type"] != "walk"],
        }
    if args.before:
        before = json.loads((args.before / "bundle.json").read_text(encoding="utf-8"))
        oldctx = before["manifest"]["coordinate_context"]["formal"]["levels"]
        comparison = {}
        for level in ("L0", "L1", "L2", "L3"):
            def roots(b, context):
                by = {r["idx"]: r for r in b["levels"][level]["segments"]}
                walks = []
                for u in context[level]["final_units"]:
                    if u["unit_type"] != "walk":
                        continue
                    ids = []
                    for i in u["segment_indices"]:
                        r = by[i]
                        ids.extend(r.get("source_root_l0_segment_indices") or [i])
                    walks.append(tuple(sorted(set(ids))))
                return walks
            old, new = roots(before, oldctx), roots(bundle, ctx)
            oldcovered, newcovered = set(i for w in old for i in w), set(i for w in new for i in w)
            comparison[level] = {
                "coordinate_basis": "root_L0_source_indices",
                "old_walk_count": len(old), "new_walk_count": len(new),
                "old_formal_walks_changed": len(set(old) - set(new)),
                "new_formal_walks": len(set(new) - set(old)),
                "newly_covered_root_atoms": sorted(newcovered - oldcovered),
                "no_longer_formal_root_atoms": sorted(oldcovered - newcovered),
                "old_boundaries_removed": sorted(set(w[-1] for w in old) - set(w[-1] for w in new)),
                "new_boundaries_added": sorted(set(w[-1] for w in new) - set(w[-1] for w in old)),
            }
        summary["comparison"] = comparison
    if args.consistency:
        prefix = build_authoritative_sidepath_outcome(rows[:-1], force_full=True, **kwargs)
        replay = build_authoritative_sidepath_outcome(rows, previous_state=prefix["next_state"], **kwargs)
        replay_contract = validate_l0_to_l4_sidepath_bundle(replay["bundle"])
        summary["incremental_full_consistency"] = {
            "update_mode": replay["update_mode"],
            "levels_equal": replay["bundle"]["levels"] == bundle["levels"],
            "formal_context_equal": replay["bundle"]["manifest"]["coordinate_context"]["formal"] == bundle["manifest"]["coordinate_context"]["formal"],
            "contract_error_count": len(replay_contract.get("errors", [])),
        }
    summary["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    write(args.output / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "comparison"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
