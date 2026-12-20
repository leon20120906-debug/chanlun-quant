"""Replay closed stock bars through the same V24 observer in an isolated run."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import load_cached_klines, parse_datetime
from chan_recursive_engine.a_share.universe import normalize_cn_symbol

from .workbench import _json_text, _read_json, _resolved_config, atomic_write, run_workbench_scan
from .workbench_report import render_stock_report


def replay_workbench(symbols: Sequence[str], config: Mapping[str, Any], *, bars: int,
                     as_of: str | None = None) -> dict[str, Any]:
    """One warmup prefix plus N subsequent bars; never writes the live state."""
    if config.get("analysis_enabled") is False:
        raise RuntimeError("A股回放已停用")
    if bars < 1 or not symbols or isinstance(symbols, str):
        raise ValueError("replay_requires_symbols_and_positive_bar_count")
    cfg = _resolved_config(config)
    cutoff = parse_datetime(as_of) if as_of else None
    if as_of and cutoff is None:
        raise ValueError("invalid_as_of")
    run_id = "replay_" + datetime.now().strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
    output = Path(cfg["output_root"]) / "replays" / run_id
    state = Path(cfg["state_root"]) / "replays" / run_id
    replay_cfg = {**cfg, "output_root": str(output), "state_root": str(state),
                  "refresh": False, "_replay_mode": True}
    results: list[dict[str, Any]] = []
    for raw_symbol in dict.fromkeys(symbols):
        symbol = normalize_cn_symbol(raw_symbol)
        if not symbol:
            raise ValueError(f"unsupported_SH_SZ_stock: {raw_symbol}")
        traces: list[dict[str, Any]] = []
        try:
            rows = load_cached_klines(cfg["cache_root"], symbol, "5M", bar_time_semantics="end")
            if cutoff:
                rows = [row for row in rows if parse_datetime(row["closed_at"]) <= cutoff]
            minimum = int(cfg.get("min_kline_count", 800))
            if len(rows) < minimum + bars:
                raise ValueError(f"need_at_least_{minimum + bars}_closed_bars_for_replay")
            # Keep the replay warmup left edge stable; future rows remain in
            # the cache but run_workbench_scan slices them before Rust/BSP.
            first = parse_datetime(rows[0]["time"])
            last = parse_datetime(rows[-1]["closed_at"])
            local_cfg = {**replay_cfg, "lookback_days": max(int(cfg.get("lookback_days", 183)),
                                                            (last - first).days + 2)}
            for row in rows[-bars - 1:]:
                clock = row["closed_at"]
                scan = run_workbench_scan([symbol], local_cfg, refresh=False, mode="live", as_of=clock)
                result = scan["results"][0]
                if not result.get("ok"):
                    raise RuntimeError(result.get("reason", "replay_prefix_failed"))
                snapshot_path = output / result["snapshot_path"]
                snapshot = _read_json(snapshot_path)
                snapshot["mode"] = "replay"
                snapshot["replay_run_id"] = run_id
                online = snapshot.get("online") or {}
                observed_clock = online.get("clock") or {}
                if observed_clock.get("as_of_bar_close_time") != clock:
                    raise RuntimeError(f"replay_clock_mismatch: {clock}: {observed_clock}")
                if snapshot["klines"][-1]["closed_at"] != clock:
                    raise RuntimeError("replay_future_input_detected")
                traces.append({"bar_close_time": clock, "kline_count": snapshot["kline_count"],
                               "status": online.get("status"), "reason": online.get("reason"),
                               "clock": observed_clock, "confirmed": online.get("confirmed") or [],
                               "contract_passed": snapshot.get("contract_validation", {}).get("passed"),
                               "algorithm_revision": snapshot["algorithm_revision"]})
                atomic_write(snapshot_path, _json_text(snapshot))
                atomic_write(output / result["report_path"], render_stock_report(snapshot))
            results.append({"symbol": symbol, "ok": True, "observed_prefixes": len(traces),
                            "report_path": result["report_path"], "traces": traces})
        except Exception as exc:
            results.append({"symbol": symbol, "ok": False, "reason": f"{type(exc).__name__}: {exc}",
                            "traces": traces})
    summary = {"schema_version": "a_share_workbench_replay_v1", "mode": "replay",
               "run_id": run_id, "output_root": str(output), "state_root": str(state),
               "stock_count": len(results), "success_count": sum(item["ok"] for item in results),
               "failure_count": sum(not item["ok"] for item in results), "results": results}
    atomic_write(output / "replay_summary.json", _json_text(summary))
    return summary
