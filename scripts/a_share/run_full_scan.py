from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Full A-share market scan — V8 (Rust L0 + official signal rules)."""
import csv, json, sys, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _paths import OUTPUT_ROOT, VER5_RELEASE_ROOT, add_project_paths

add_project_paths()

from chan_recursive_engine.a_share.models import StockMeta
from chan_recursive_engine.a_share.batch_runner import scan_symbol

CONFIG = {
    "base_level": "5M", "lookback_days": 365, "data_source": "tdx",
    "cache_root": "data/a_share/kline_cache", "max_retry": 1, "max_bars": 20000,
    "min_kline_count": 500, "refresh": False, "max_depth": 2,
    "recursive_refinement_enabled": True,
    "buy_point": {"allowed_l0_statuses": ["watching","candidate","triggered"], "max_latest_anchor_distance_pct": 0.15},
    "scoring": {"weights": {}},
}
MAX_WORKERS = 8

def do_scan(stock):
    try:
        r = scan_symbol(stock=stock, config=CONFIG)
        d = r.diagnostics or {}
        sc = d.get("segment_counts", {})
        return {
            "symbol": stock.symbol, "name": stock.name, "ok": r.ok,
            "reason": r.reason, "candidates": r.candidate_count,
            "diag": {"kline_count": d.get("kline_count",0), "L0": sc.get("L0",0), "L1": sc.get("L1",0), "L2": sc.get("L2",0)},
            "l2_dir": d.get("l2_direction","?"),
        }
    except Exception as e:
        return {"symbol": stock.symbol, "name": stock.name, "ok": False, "reason": str(e)[:100], "candidates": 0, "diag": {}, "l2_dir": "?"}

def main():
    csv_path = VER5_RELEASE_ROOT / "config" / "a_share_full_universe.csv"
    out_dir = OUTPUT_ROOT / "a_share_scan_ver6"  # legacy artifact name retained for consumer compatibility
    out_dir.mkdir(parents=True, exist_ok=True)

    with open(csv_path, encoding="utf-8-sig") as f:
        raw = list(csv.DictReader(f))
    stocks = [StockMeta(symbol=r.get("symbol","").strip(), name=r.get("name","").strip()) for r in raw if r.get("symbol","").strip()]
    total = len(stocks)
    print(f"Stocks: {total}  Workers: {MAX_WORKERS}")
    print(f"Output: {out_dir}\n")

    started = time.time()
    ok = fail = cand = 0
    results = []

    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(do_scan, s): s for s in stocks}
        for i, f in enumerate(as_completed(futures), 1):
            r = f.result()
            results.append(r)
            if r["ok"]: ok += 1
            else: fail += 1
            cand += r["candidates"]
            if i % 200 == 0:
                e = time.time() - started
                rate = i/e if e>0 else 0
                eta = (total-i)/rate if rate>0 else 0
                print(f"[{i}/{total}] {e:.0f}s ok={ok} fail={fail} cand={cand} rate={rate:.1f}/s eta={eta:.0f}s")

    elapsed = time.time() - started
    print(f"\n{'='*60}")
    print(f"DONE: {ok} OK, {fail} FAIL, {cand} candidates")
    print(f"Time: {elapsed:.0f}s ({elapsed/60:.1f}min)  Rate: {total/elapsed:.1f}/s")
    print(f"{'='*60}")

    with open(out_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump({"ran_at": datetime.now().isoformat(), "config": CONFIG, "total": total, "ok": ok, "fail": fail, "candidates": cand, "elapsed_s": round(elapsed,1), "results": results}, f, ensure_ascii=False, indent=2)

    top = sorted([r for r in results if r["candidates"]>0], key=lambda r: r["candidates"], reverse=True)
    print(f"\nTop by candidates:")
    for r in top[:30]:
        d = r["diag"]
        print(f"  {r['symbol']} {r['name']:8s} cand={r['candidates']} L0={d.get('L0',0)} L1={d.get('L1',0)} L2={d.get('L2',0)} l2={r['l2_dir']}")

if __name__ == "__main__":
    main()
