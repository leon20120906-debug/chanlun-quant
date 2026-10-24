"""Offline closed-prefix replay of the production observation path; forced no-send."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _paths import REPO_ROOT, add_project_paths
add_project_paths()
from audit.replay_bsp_online_prefixes import iter_l0_prefix_journal
from a_share_scanner import scanner
from a_share_scanner.l0_end_observer import _prefix_proof
from a_share_scanner.production_runtime import RunLock
from chan_recursive_engine.a_share.kline_cache import cache_path_for_symbol, load_cached_klines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="全部内部笔预判逐闭合5M回放；禁止发送和生产发布")
    parser.add_argument("--cases-json", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, default=REPO_ROOT / "var/a_share/cache")
    parser.add_argument("--state-root", type=Path, default=REPO_ROOT / "var/a_share/state")
    parser.add_argument("--rust-bin", type=Path, default=REPO_ROOT / "rust_core/target/release/seg_runner.exe")
    args = parser.parse_args(argv)
    transcript = args.output_dir / "prefixes.jsonl"
    if transcript.exists():
        parser.error("output transcript already exists; use a fresh isolated directory")
    cases = json.loads(args.cases_json.read_text(encoding="utf-8-sig"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    build_authority = scanner.build_l0_to_l4_delivery
    run_rust = scanner.run_rust_l0
    cache = {}
    builds = hits = success = failed = 0
    sources = {}
    pointer = args.state_root / "daily_buy/latest_success.json"
    pointer_before = None

    def authority_once(source, **kwargs):
        nonlocal builds, hits
        key = (kwargs["symbol"], json.dumps(source, sort_keys=True, separators=(",", ":")))
        if key not in cache:
            cache[key] = build_authority(source, **kwargs)
            builds += 1
        else:
            hits += 1
        return cache[key]

    scanner.build_l0_to_l4_delivery = authority_once
    try:
        with RunLock(args.state_root / "a_share_daily_scan.lock"), transcript.open("x", encoding="utf-8") as stream:
            pointer_before = hashlib.sha256(pointer.read_bytes()).hexdigest() if pointer.exists() else None
            for case_index, case in enumerate(cases):
                symbol = str(case["symbol"])
                path = cache_path_for_symbol(args.cache_root, symbol, "5M")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                rows = load_cached_klines(args.cache_root, symbol, "5M", bar_time_semantics="end")
                start, end = int(case["start_prefix"]), int(case["end_prefix"])
                if not 1 <= start <= end < len(rows):
                    raise ValueError("case needs a later cached row proving every replayed prefix is closed")
                sources[symbol] = {"path": str(path.resolve()), "sha256": digest}
                state = {}
                for raw in iter_l0_prefix_journal(runner=args.rust_bin, rows=rows[:end], warmup_count=start,
                        replay_bars=end-start, base_level="5M", input_path=args.output_dir / f"rust_input_{case_index}.json"):
                    count = raw["prefix_bar_count"]
                    prefix = rows[:count]
                    # Generic journal close_time adds a period; stock input is
                    # already close-labelled. Bind to original rows, never shift.
                    assert raw["terminal_source"]["as_of_bar_time"] == prefix[-1]["time"]
                    assert all(p["end_bar_idx"] < count for p in raw["terminal_source"]["strokes"])
                    observed = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="microseconds")
                    scanner.run_rust_l0 = lambda *_a, **_k: raw
                    step = {"symbol": symbol, "case_index": case_index, "prefix_rows": count,
                            "market_cutoff": prefix[-1]["time"], "actually_processed_at": observed,
                            "cache_prefix_sha256": _prefix_proof(prefix)["digest"],
                            "prediction_candidates": [], "prediction_followups": [], "no_send": True}
                    try:
                        result = scanner.analyze_official_snapshot(symbol=symbol, base_level="5M", klines=prefix,
                            rust_bin=args.rust_bin, include_l0_signals=True, l0_end_previous=state,
                            l0_end_observed_at=observed, l0_end_replay=True)
                        state = result["l0_end_state_proposal"]
                        public = result["l0_watch_bundle"]["end_observations"]
                        step.update(contract_passed=result["contract_validation"]["passed"],
                                    prediction_candidates=public["prediction_candidates"],
                                    ended_predictions=public["ended_predictions"],
                                    internal_analyses=[e["internal_structure_analysis"] for e in public["events"]],
                                    price_events=public["events"], ended_price_events=public["ended_events"],
                                    first_buy_count=len([e for e in result["l0_signal_bundle"]["recommendations"] if e["bsp_code"] == "1B"]),
                                    third_buy_count=len([e for e in result["l0_signal_bundle"]["recommendations"] if e["bsp_code"] == "3B"]))
                        step["prediction_followups"] = [{**e["internal_prediction"],
                            "native_segment_end": e.get("native_segment_end") or {}}
                            for e in state["records"].values() if e.get("internal_prediction")]
                        success += 1
                    except Exception as exc:
                        step.update(contract_passed=False, error=f"{type(exc).__name__}: {exc}")
                        # A failed prefix cannot bridge discovery/state continuity.
                        state = {}
                        failed += 1
                    stream.write(json.dumps(step, ensure_ascii=False) + "\n")
                    stream.flush()
                    print(json.dumps({"symbol": symbol, "prefix_rows": count,
                        "ok": step["contract_passed"], "predictions": len(step["prediction_candidates"])}), flush=True)
                assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
            pointer_after = hashlib.sha256(pointer.read_bytes()).hexdigest() if pointer.exists() else None
            assert pointer_after == pointer_before
    finally:
        scanner.run_rust_l0 = run_rust
        scanner.build_l0_to_l4_delivery = build_authority
    manifest = {"cases": cases, "successful_prefixes": success, "failed_prefixes": failed,
        "authority_builds": builds, "authority_exact_source_cache_hits": hits,
        "one_rust_stream_per_case": True, "internal_classifier_at_most_one_per_bound_parent_snapshot": True,
        "no_send": True, "production_published": False, "latest_success_sha256_unchanged": pointer_before,
        "sources": sources, "selection": "targeted_engineering_windows_not_representative",
        "replay_discovery_scope": "first_processed_prefix_in_requested_window_not_historical_earliest"}
    (args.output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False), flush=True)
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
