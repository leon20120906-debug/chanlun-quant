from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .buy_points import evaluate_buy_points
from .models import StockMeta, SymbolScanResult
from .report import write_daily_reports
from .scoring import score_candidates


def _seg(idx: int, t1: str, t2: str, p1: float, p2: float) -> dict[str, Any]:
    return {
        "idx": int(idx),
        "name": f"seg{idx}",
        "t1": str(t1),
        "t2": str(t2),
        "p1": float(p1),
        "p2": float(p2),
        "high": max(float(p1), float(p2)),
        "low": min(float(p1), float(p2)),
        "is_sure": True,
    }


def build_first_center_third_buy_fixture(symbol: str = "sz.300750", name: str = "样例一") -> dict[str, Any]:
    layers = {
        "L2": [_seg(10, "2026.04.17 10:00:00", "2026.04.17 11:00:00", 10.0, 15.0)],
        "L1": [
            _seg(1, "2026.04.17 10:00:00", "2026.04.17 10:10:00", 10.0, 8.0),
            _seg(2, "2026.04.17 10:10:00", "2026.04.17 10:20:00", 8.0, 11.0),
            _seg(3, "2026.04.17 10:20:00", "2026.04.17 10:30:00", 11.0, 9.0),
            _seg(4, "2026.04.17 10:30:00", "2026.04.17 10:40:00", 9.0, 13.0),
            _seg(5, "2026.04.17 10:40:00", "2026.04.17 10:50:00", 13.0, 11.5),
        ],
        "L0": [
            _seg(100, "2026.04.17 10:40:00", "2026.04.17 10:45:00", 13.0, 11.9),
            _seg(101, "2026.04.17 10:45:00", "2026.04.17 10:47:00", 11.9, 12.4),
            _seg(102, "2026.04.17 10:47:00", "2026.04.17 10:50:00", 12.4, 11.8),
        ],
    }
    klines = [
        {
            "time": "2026-04-17 10:45:00",
            "open": 11.4,
            "high": 11.9,
            "low": 11.3,
            "close": 11.8,
            "volume": 1000.0,
            "symbol": str(symbol),
        },
        {
            "time": "2026-04-17 10:50:00",
            "open": 11.8,
            "high": 12.1,
            "low": 11.7,
            "close": 12.0,
            "volume": 1300.0,
            "symbol": str(symbol),
        },
    ]
    return {
        "stock": StockMeta(symbol=str(symbol), name=str(name)),
        "layers": layers,
        "klines": klines,
    }


def build_dry_run_fixtures() -> list[dict[str, Any]]:
    return [
        build_first_center_third_buy_fixture("sz.300750", "样例三买"),
        build_first_center_third_buy_fixture("sh.600000", "样例主板"),
    ]


def run_dry_run(
    *,
    output_dir: str | Path,
    trade_date: str = "",
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    conf = dict(config or {})
    candidates = []
    results: list[SymbolScanResult] = []
    for fixture in build_dry_run_fixtures():
        stock = fixture["stock"]
        raw_candidates = evaluate_buy_points(
            symbol=stock.symbol,
            name=stock.name,
            layers=fixture["layers"],
            klines=fixture["klines"],
            base_level=str(conf.get("base_level") or "5M"),
            meta=stock.to_dict(),
            config=dict(conf.get("buy_point") or {}),
        )
        scored = score_candidates(raw_candidates, config=dict(conf.get("scoring") or {}))
        candidates.extend(scored)
        results.append(
            SymbolScanResult(
                symbol=stock.symbol,
                name=stock.name,
                ok=True,
                reason="dry_run_fixture",
                candidate_count=int(len(scored)),
                candidates=scored,
                diagnostics={
                    "mode": "dry_run",
                    "segment_counts": {level: len(items) for level, items in fixture["layers"].items()},
                },
            )
        )

    ranked = score_candidates(candidates, config=dict(conf.get("scoring") or {}))
    resolved_trade_date = str(trade_date or conf.get("end_date") or datetime.now().strftime("%Y-%m-%d"))
    paths = write_daily_reports(
        candidates=ranked,
        results=results,
        output_dir=output_dir,
        trade_date=resolved_trade_date,
        meta={
            "mode": "dry_run",
            "fixture_count": int(len(results)),
        },
    )
    return {
        "mode": "dry_run",
        "trade_date": resolved_trade_date,
        "candidate_count": int(len(ranked)),
        "result_count": int(len(results)),
        "candidates": ranked,
        "results": results,
        "files": paths,
    }
