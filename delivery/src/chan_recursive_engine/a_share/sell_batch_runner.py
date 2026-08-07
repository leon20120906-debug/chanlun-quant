from __future__ import annotations

import traceback
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .batch_runner import build_layers_from_klines, build_structure_diagnostics
from .kline_cache import load_or_fetch_symbol_klines, resolve_scan_dates
from .models import StockMeta
from .sell_models import SellSymbolScanResult
from .sell_points import evaluate_sell_points
from .sell_scoring import score_sell_candidates
from .universe import normalize_stock_meta


def scan_sell_symbol(
    *,
    stock: StockMeta,
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> SellSymbolScanResult:
    meta = normalize_stock_meta(stock)
    if meta is None:
        return SellSymbolScanResult(symbol=stock.symbol, name=stock.name, ok=False, reason="symbol_filtered")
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
            return SellSymbolScanResult(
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
        candidates = evaluate_sell_points(
            symbol=meta.symbol,
            name=meta.name,
            layers=layers,
            klines=rows,
            base_level=base_level,
            meta=meta.to_dict(),
            config=dict(config.get("sell_point") or {}),
        )
        scored = score_sell_candidates(candidates, config=dict(config.get("sell_scoring") or config.get("scoring") or {}))
        diagnostics = build_structure_diagnostics(
            symbol=meta.symbol,
            base_level=base_level,
            klines=rows,
            layers=layers,
            meta=meta.to_dict(),
        )
        return SellSymbolScanResult(
            symbol=meta.symbol,
            name=meta.name,
            ok=True,
            reason="ok",
            candidate_count=int(len(scored)),
            candidates=scored,
            diagnostics=diagnostics,
        )
    except Exception as exc:
        return SellSymbolScanResult(
            symbol=meta.symbol,
            name=meta.name,
            ok=False,
            reason=str(exc),
            diagnostics={"traceback": traceback.format_exc()},
        )


def run_daily_sell_scan(
    *,
    stocks: Sequence[StockMeta],
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    started_at = datetime.now()
    max_workers = max(1, int(config.get("max_workers", 4)))
    executor_mode = str(config.get("executor") or "thread").strip().lower()
    results: list[SellSymbolScanResult] = []
    if max_workers <= 1:
        for stock in stocks:
            results.append(scan_sell_symbol(stock=stock, config=config, fetcher=fetcher))
    else:
        executor_cls = ProcessPoolExecutor if executor_mode == "process" and fetcher is None else ThreadPoolExecutor
        with executor_cls(max_workers=max_workers) as executor:
            futures = [executor.submit(scan_sell_symbol, stock=stock, config=config, fetcher=fetcher) for stock in stocks]
            for future in as_completed(futures):
                results.append(future.result())

    all_candidates = [candidate for result in results for candidate in result.candidates]
    scored = score_sell_candidates(all_candidates, config=dict(config.get("sell_scoring") or config.get("scoring") or {}))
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
