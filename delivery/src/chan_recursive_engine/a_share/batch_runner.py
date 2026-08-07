from __future__ import annotations

import traceback
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .rust_bridge import compute_l0_via_rust
from chan_recursive_engine.pipeline.alternating_group_flow import run_alternating_group_flow_from_l0_segments
from chan_recursive_engine.signals.context import build_signal_context
from chan_recursive_engine.signals.l1_profile import build_l1_path_profile
from chan_recursive_engine.signals.hierarchy import last_effective_segment, segment_net_direction

from .buy_points import evaluate_buy_points
from .kline_cache import load_or_fetch_symbol_klines, resolve_scan_dates
from .models import StockMeta, SymbolScanResult
from .scoring import score_candidates
from .universe import normalize_stock_meta


def _latest_close(rows: Sequence[Mapping[str, Any]]) -> float:
    if not rows:
        return 0.0
    try:
        return float(dict(rows[-1]).get("close", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def build_structure_diagnostics(
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]],
    layers: Mapping[str, Sequence[Mapping[str, Any]]],
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from chan_recursive_engine.signals.hierarchy import _l2_center_direction
    l2_direction = _l2_center_direction(layers.get("L2") or [])
    context = build_signal_context(
        symbol=symbol,
        base_level=base_level,
        layers=layers,
        klines=klines,
        meta=meta,
    )
    profile = build_l1_path_profile(context)
    return {
        "kline_count": int(len(klines)),
        "actual_range": {
            "start": str(dict(klines[0]).get("time") if klines else ""),
            "end": str(dict(klines[-1]).get("time") if klines else ""),
        },
        "latest_close": _latest_close(klines),
        "segment_counts": {str(level): int(len(items)) for level, items in layers.items()},
        "l2_direction": str(l2_direction),
        "l2_segment": dict(last_effective_segment(layers.get("L2") or []) or {}),
        "l1_profile": {
            "expected_side": str(profile.expected_side),
            "expected_bsp_type": str(profile.expected_bsp_type),
            "status": str(profile.status),
            "current_phase": str(profile.current_phase),
            "center_count": int(profile.center_count),
            "center_mode": str(profile.center_mode),
            "watch_l1_segment_idx": profile.watch_l1_segment_idx,
            "latest_l1_price": float(profile.latest_l1_price),
            "center_edge_position": str(profile.center_edge_position),
        },
    }


def build_layers_from_klines(
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]],
    max_depth: int = 2,
    recursive_refinement_enabled: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    l0_segments = compute_l0_via_rust(klines)
    flow = run_alternating_group_flow_from_l0_segments(
        source_segments=l0_segments,
        ab_min_run_len=1,
        ab_confirm_opposite_len=1,
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
        enable_recursive_refinement=bool(recursive_refinement_enabled),
        recursive_payload={
            "info": {
                "symbol": str(symbol),
                "base_level": str(base_level).upper(),
                "max_depth": int(max_depth),
            },
            "layers": [],
        },
    )
    derived = dict(flow.get("_derived") or {})
    l1_projection = dict(flow.get("l1_projection") or {})
    l2_projection = dict(flow.get("l2_projection") or {})
    return {
        "L0": [dict(item) for item in list(derived.get("l0_segments") or l0_segments)],
        "L1": [dict(item) for item in list(l1_projection.get("final_l1_segments") or [])],
        "L2": [dict(item) for item in list(l2_projection.get("final_l2_segments") or [])],
    }


def scan_symbol(
    *,
    stock: StockMeta,
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> SymbolScanResult:
    meta = normalize_stock_meta(stock)
    if meta is None:
        return SymbolScanResult(symbol=stock.symbol, name=stock.name, ok=False, reason="symbol_filtered")
    try:
        base_level = str(config.get("base_level") or "5M").upper()
        start_dt, end_dt = resolve_scan_dates(
            end_date=str(config.get("end_date") or ""),
            lookback_days=int(config.get("lookback_days", 183)),
        )
        rows = load_or_fetch_symbol_klines(
            symbol=meta.symbol,
            cache_root=Path(str(config.get("cache_root") or "data/a_share/kline_cache")),
            base_level=base_level,
            start_dt=start_dt,
            end_dt_exclusive=end_dt,
            data_source=str(config.get("data_source") or "tdx"),
            max_retry=int(config.get("max_retry", 3)),
            max_bars=int(config.get("max_bars", 20000)),
            refresh=bool(config.get("refresh", True)),
            fetcher=fetcher,
            min_rows_for_cache=int(config.get("min_kline_count", 800)),
        )
        min_kline_count = int(config.get("min_kline_count", 800))
        if len(rows) < min_kline_count:
            return SymbolScanResult(
                symbol=meta.symbol,
                name=meta.name,
                ok=False,
                reason=f"kline_count_below_{min_kline_count}",
                diagnostics={"kline_count": int(len(rows))},
            )
        layers = build_layers_from_klines(
            symbol=meta.symbol,
            base_level=base_level,
            klines=rows,
            max_depth=int(config.get("max_depth", 2)),
            recursive_refinement_enabled=bool(config.get("recursive_refinement_enabled", True)),
        )
        candidates = evaluate_buy_points(
            symbol=meta.symbol,
            name=meta.name,
            layers=layers,
            klines=rows,
            base_level=base_level,
            meta=meta.to_dict(),
            config=dict(config.get("buy_point") or {}),
        )
        scored = score_candidates(candidates, config=dict(config.get("scoring") or {}))
        diagnostics = build_structure_diagnostics(
            symbol=meta.symbol,
            base_level=base_level,
            klines=rows,
            layers=layers,
            meta=meta.to_dict(),
        )
        return SymbolScanResult(
            symbol=meta.symbol,
            name=meta.name,
            ok=True,
            reason="ok",
            candidate_count=int(len(scored)),
            candidates=scored,
            diagnostics=diagnostics,
        )
    except Exception as exc:
        return SymbolScanResult(
            symbol=meta.symbol,
            name=meta.name,
            ok=False,
            reason=str(exc),
            diagnostics={"traceback": traceback.format_exc()},
        )


def run_daily_scan(
    *,
    stocks: Sequence[StockMeta],
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    started_at = datetime.now()
    max_workers = max(1, int(config.get("max_workers", 4)))
    executor_mode = str(config.get("executor") or "thread").strip().lower()
    results: list[SymbolScanResult] = []
    if max_workers <= 1:
        for stock in stocks:
            results.append(scan_symbol(stock=stock, config=config, fetcher=fetcher))
    else:
        executor_cls = ProcessPoolExecutor if executor_mode == "process" and fetcher is None else ThreadPoolExecutor
        with executor_cls(max_workers=max_workers) as executor:
            futures = [executor.submit(scan_symbol, stock=stock, config=config, fetcher=fetcher) for stock in stocks]
            for future in as_completed(futures):
                results.append(future.result())

    all_candidates = [candidate for result in results for candidate in result.candidates]
    scored = score_candidates(all_candidates, config=dict(config.get("scoring") or {}))
    top_n = int(config.get("top_n", 20))
    watch_n = int(config.get("watch_n", 80))
    selected = scored[: max(top_n, watch_n)]
    finished_at = datetime.now()
    return {
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
        "stock_count": int(len(stocks)),
        "success_count": int(sum(1 for item in results if item.ok)),
        "failure_count": int(sum(1 for item in results if not item.ok)),
        "candidate_count": int(len(scored)),
        "selected_count": int(len(selected)),
        "executor": executor_mode if fetcher is None else "thread",
        "candidates": selected,
        "results": results,
    }
