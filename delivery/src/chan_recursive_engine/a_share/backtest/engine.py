from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..batch_runner import build_layers_from_klines
from ..kline_cache import load_cached_klines
from ..models import BuyPointCandidate, StockMeta
from ..scoring import score_candidates
from ..universe import normalize_universe
from .metrics import BacktestMetrics, compute_metrics


def _extract_date(time_str: str) -> str:
    """Extract YYYY-MM-DD date prefix from a kline time string."""
    return str(time_str or "")[:10]


def _close_on_date(klines: Sequence[Mapping[str, Any]], target_date: str) -> float | None:
    """Return the close price of the last bar on *target_date*, or None."""
    matching = [r for r in klines if _extract_date(str(r.get("time", ""))) == target_date]
    if not matching:
        return None
    try:
        return float(matching[-1].get("close", 0.0) or 0.0)
    except (TypeError, ValueError):
        return None


def _forward_close(
    klines: Sequence[Mapping[str, Any]],
    from_date: str,
    days_ahead: int,
    all_trading_dates: Sequence[str],
) -> float | None:
    """Return the close N trading days after *from_date*, or None if unavailable."""
    try:
        idx = list(all_trading_dates).index(from_date)
    except ValueError:
        return None
    target_idx = idx + days_ahead
    if target_idx >= len(all_trading_dates):
        return None
    return _close_on_date(klines, all_trading_dates[target_idx])


FORWARD_HORIZONS: list[tuple[str, int]] = [
    ("fwd_return_1d", 1),
    ("fwd_return_3d", 3),
    ("fwd_return_5d", 5),
    ("fwd_return_10d", 10),
    ("fwd_return_20d", 20),
]


@dataclass
class BacktestCandidate:
    """A single candidate signal produced during a backtest scan."""

    symbol: str
    name: str
    scan_date: str  # YYYY-MM-DD
    buy_type: str
    score: float
    entry_price: float
    anchor_price: float

    fwd_return_1d: float | None = None
    fwd_return_3d: float | None = None
    fwd_return_5d: float | None = None
    fwd_return_10d: float | None = None
    fwd_return_20d: float | None = None

    raw_candidate: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "scan_date": self.scan_date,
            "buy_type": self.buy_type,
            "score": round(float(self.score), 4),
            "entry_price": round(float(self.entry_price), 8),
            "anchor_price": round(float(self.anchor_price), 8),
            "fwd_return_1d": round(self.fwd_return_1d, 6) if self.fwd_return_1d is not None else None,
            "fwd_return_3d": round(self.fwd_return_3d, 6) if self.fwd_return_3d is not None else None,
            "fwd_return_5d": round(self.fwd_return_5d, 6) if self.fwd_return_5d is not None else None,
            "fwd_return_10d": round(self.fwd_return_10d, 6) if self.fwd_return_10d is not None else None,
            "fwd_return_20d": round(self.fwd_return_20d, 6) if self.fwd_return_20d is not None else None,
        }


@dataclass
class BacktestResult:
    """Complete result of a backtest run."""

    config: dict[str, Any]
    candidates: list[BacktestCandidate] = field(default_factory=list)
    daily_counts: dict[str, int] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)
    metrics: BacktestMetrics | None = None


class BacktestEngine:
    """Simulate historical daily scans and track predictive performance.

    For each trading day in the configured range the engine slices cached
    kline data as it was known on that day, runs the same layer-building
    and buy-point evaluation pipeline used by ``scan_symbol``, and records
    every generated candidate.  Forward returns are then computed by looking
    up future close prices from the full (unsliced) kline cache.

    Parameters
    ----------
    config : dict
        Configuration dictionary.  Supported keys:

        * ``cache_root`` (str) – path to the kline cache root directory
        * ``base_level`` (str) – kline frequency, e.g. ``'5M'``
        * ``start_date`` (str, optional) – earliest backtest date ``YYYY-MM-DD``
        * ``end_date`` (str, optional) – latest backtest date ``YYYY-MM-DD``
        * ``min_kline_count`` (int) – minimum bars required to scan a stock
        * ``max_depth`` (int) – recursive refinement depth
        * ``recursive_refinement_enabled`` (bool)
        * ``step_days`` (int) – scan every N trading days (default 1)
        * ``buy_point`` (dict) – passed to ``evaluate_buy_points``
        * ``scoring`` (dict) – passed to ``score_candidates``
        * ``universe`` (list[StockMeta | dict]) – stocks to scan
        * ``verbose`` (bool) – print progress per day (default False)
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self._config = dict(config)
        self._full_klines: dict[str, list[dict[str, Any]]] = {}
        self._trading_dates: list[str] = []
        self._result: BacktestResult | None = None

    # ------------------------------------------------------------------
    # Public entry-point
    # ------------------------------------------------------------------

    def run(self) -> BacktestResult:
        """Execute the full backtest and return a populated result.

        1. Resolve & normalise the stock universe.
        2. Pre-load full cached klines for every stock.
        3. Derive sorted trading dates from the union of kline timestamps.
        4. For each scan date, slice klines, detect candidates.
        5. Compute forward returns against the full kline set.
        6. Compute aggregate metrics.
        """
        stocks = self._resolve_universe()
        self._load_full_klines(stocks)
        self._trading_dates = self._compute_trading_dates()

        step_days = max(1, int(self._config.get("step_days", 1)))
        scan_dates = self._trading_dates[::step_days]

        all_candidates: list[BacktestCandidate] = []
        daily_counts: dict[str, int] = {}
        errors: list[dict[str, Any]] = []

        for idx, date in enumerate(scan_dates):
            try:
                day_candidates = self._scan_day(date, stocks)
                all_candidates.extend(day_candidates)
                daily_counts[date] = len(day_candidates)
                if self._config.get("verbose"):
                    print(
                        f"[{idx + 1}/{len(scan_dates)}] {date}  "
                        f"{daily_counts[date]} candidates"
                    )
            except Exception as exc:
                msg = f"[{date}] scan error: {exc}"
                errors.append({"date": date, "error": str(exc), "traceback": traceback.format_exc()})
                if self._config.get("verbose"):
                    print(msg)

        self._compute_forward_returns(all_candidates)
        metrics = compute_metrics(all_candidates, self._full_klines)

        result = BacktestResult(
            config=self._config,
            candidates=all_candidates,
            daily_counts=daily_counts,
            errors=errors,
            metrics=metrics,
        )
        self._result = result
        return result

    # ------------------------------------------------------------------
    # Universe resolution
    # ------------------------------------------------------------------

    def _resolve_universe(self) -> list[StockMeta]:
        raw = self._config.get("universe")
        if raw is None:
            return []

        # If it is a string path, load CSV via universe helper
        if isinstance(raw, str):
            from ..universe import load_universe_csv

            return load_universe_csv(raw)

        if isinstance(raw, (list, tuple)):
            return normalize_universe(raw)

        return []

    # ------------------------------------------------------------------
    # Kline pre-loading
    # ------------------------------------------------------------------

    def _load_full_klines(self, stocks: Sequence[StockMeta]) -> None:
        cache_root = Path(str(self._config.get("cache_root") or "data/a_share/kline_cache"))
        base_level = str(self._config.get("base_level") or "5M").upper()
        for stock in stocks:
            klines = load_cached_klines(cache_root, stock.symbol, base_level)
            if klines:
                self._full_klines[stock.symbol] = list(klines)

    # ------------------------------------------------------------------
    # Trading date derivation
    # ------------------------------------------------------------------

    def _compute_trading_dates(self) -> list[str]:
        dates: set[str] = set()
        for rows in self._full_klines.values():
            for row in rows:
                d = _extract_date(str(row.get("time", "")))
                if d:
                    dates.add(d)

        sorted_dates = sorted(dates)
        start = str(self._config.get("start_date") or "")
        end = str(self._config.get("end_date") or "")
        if start:
            sorted_dates = [d for d in sorted_dates if d >= start]
        if end:
            sorted_dates = [d for d in sorted_dates if d <= end]
        return sorted_dates

    # ------------------------------------------------------------------
    # Kline slicing (avoid look-ahead bias)
    # ------------------------------------------------------------------

    @staticmethod
    def _slice_klines(
        klines: Sequence[Mapping[str, Any]],
        up_to_date: str,
    ) -> list[dict[str, Any]]:
        """Return only rows whose date is <= *up_to_date* (inclusive)."""
        return [dict(r) for r in klines if _extract_date(str(r.get("time", ""))) <= up_to_date]

    # ------------------------------------------------------------------
    # Single stock / single date scan
    # ------------------------------------------------------------------

    def _scan_stock_on_date(
        self,
        stock: StockMeta,
        date: str,
    ) -> list[BuyPointCandidate]:
        symbol = stock.symbol
        full = self._full_klines.get(symbol, [])
        sliced = self._slice_klines(full, date)

        min_kline_count = int(self._config.get("min_kline_count", 800))
        if len(sliced) < min_kline_count:
            return []

        base_level = str(self._config.get("base_level") or "5M").upper()
        try:
            layers = build_layers_from_klines(
                symbol=symbol,
                base_level=base_level,
                klines=sliced,
                max_depth=int(self._config.get("max_depth", 2)),
                recursive_refinement_enabled=bool(
                    self._config.get("recursive_refinement_enabled", True)
                ),
            )
        except Exception:
            return []

        try:
            candidates = score_candidates(
                self._evaluate(symbol, stock.name, layers, sliced, base_level, stock),
                config=dict(self._config.get("scoring") or {}),
            )
        except Exception:
            return []

        return candidates

    def _evaluate(
        self,
        symbol: str,
        name: str,
        layers: dict[str, list[dict[str, Any]]],
        klines: list[dict[str, Any]],
        base_level: str,
        stock: StockMeta,
    ) -> list[BuyPointCandidate]:
        from ..buy_points import evaluate_buy_points

        return evaluate_buy_points(
            symbol=symbol,
            name=name,
            layers=layers,
            klines=klines,
            base_level=base_level,
            meta=stock.to_dict(),
            config=dict(self._config.get("buy_point") or {}),
        )

    # ------------------------------------------------------------------
    # Full-day scan
    # ------------------------------------------------------------------

    def _scan_day(
        self,
        date: str,
        stocks: Sequence[StockMeta],
    ) -> list[BacktestCandidate]:
        results: list[BacktestCandidate] = []
        for stock in stocks:
            buy_candidates = self._scan_stock_on_date(stock, date)
            for c in buy_candidates:
                results.append(
                    BacktestCandidate(
                        symbol=c.symbol,
                        name=c.name,
                        scan_date=date,
                        buy_type=c.buy_type,
                        score=c.score,
                        entry_price=c.latest_price,
                        anchor_price=c.anchor_price,
                        raw_candidate=c.to_dict(),
                    )
                )
        return results

    # ------------------------------------------------------------------
    # Forward-return attribution
    # ------------------------------------------------------------------

    def _compute_forward_returns(self, candidates: list[BacktestCandidate]) -> None:
        all_dates = self._trading_dates
        for c in candidates:
            full = self._full_klines.get(c.symbol, [])
            for attr, days in FORWARD_HORIZONS:
                future_close = _forward_close(full, c.scan_date, days, all_dates)
                if future_close is not None and c.entry_price > 0.0:
                    ret = (future_close - c.entry_price) / c.entry_price
                    setattr(c, attr, ret)
