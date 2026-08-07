from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

FORWARD_KEYS: list[str] = [
    "fwd_return_1d",
    "fwd_return_3d",
    "fwd_return_5d",
    "fwd_return_10d",
    "fwd_return_20d",
]

TRADING_DAYS_PER_YEAR = 252


def _safe_mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _safe_median(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def _win_rate(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(1 for v in values if v > 0.0) / len(values)


def _max_drawdown(returns: Sequence[float]) -> float:
    """Peak-to-trough drawdown from a cumulative return series."""
    peak = 0.0
    max_dd = 0.0
    for r in returns:
        peak = max(peak, r)
        dd = (peak - r) / (abs(peak) + 1e-9) if peak != 0 else 0.0
        max_dd = max(max_dd, dd)
    return max_dd


def _annualized_sharpe(returns: Sequence[float], hold_days: int) -> float:
    """Annualised Sharpe from a series of *hold_days* returns."""
    if len(returns) < 2:
        return 0.0
    mean = _safe_mean(returns)
    std = 0.0
    # population std
    if len(returns) > 1:
        sq_diffs = [(r - mean) ** 2 for r in returns]
        std = math.sqrt(sum(sq_diffs) / (len(returns) - 1))
    if std == 0:
        return 0.0
    # annualisation factor: sqrt(252 / hold_days)
    ann_factor = math.sqrt(TRADING_DAYS_PER_YEAR / max(1, hold_days))
    return mean / std * ann_factor


def _profit_factor(returns: Sequence[float]) -> float:
    gross_profit = sum(r for r in returns if r > 0.0)
    gross_loss = abs(sum(r for r in returns if r < 0.0))
    if gross_loss == 0.0:
        return float("inf") if gross_profit > 0 else 0.0
    return gross_profit / gross_loss


def _bucket_decile(values: list[tuple[float, float]]) -> dict[str, dict[str, Any]]:
    """Group (score, return) pairs into deciles by score."""
    if not values:
        return {}
    sorted_vals = sorted(values, key=lambda x: x[0])
    n = len(sorted_vals)
    bucket_size = max(1, n // 10)
    result: dict[str, dict[str, Any]] = {}
    for dec in range(10):
        start = dec * bucket_size
        end = start + bucket_size if dec < 9 else n
        chunk = sorted_vals[start:end]
        if not chunk:
            continue
        returns = [r for _, r in chunk]
        label = f"decile_{dec + 1}"
        score_min = min(s for s, _ in chunk)
        score_max = max(s for s, _ in chunk)
        result[label] = {
            "count": len(chunk),
            "score_min": round(score_min, 2),
            "score_max": round(score_max, 2),
            "avg_return_5d": round(_safe_mean(returns), 6),
            "win_rate_5d": round(_win_rate(returns), 4),
        }
    return result


@dataclass
class BacktestMetrics:
    """Aggregated performance metrics for a backtest run."""

    total_signals: int = 0
    total_days: int = 0
    total_stocks: int = 0
    avg_signals_per_day: float = 0.0

    # 5-day horizon
    win_rate_5d: float = 0.0
    avg_return_5d: float = 0.0
    median_return_5d: float = 0.0

    # 10-day horizon
    win_rate_10d: float = 0.0
    avg_return_10d: float = 0.0
    median_return_10d: float = 0.0

    # 20-day horizon
    win_rate_20d: float = 0.0
    avg_return_20d: float = 0.0

    # Risk
    sharpe_ratio: float = 0.0  # annualised, based on 5d returns
    max_drawdown: float = 0.0
    profit_factor: float = 0.0

    # Breakdowns
    by_buy_type: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_score_decile: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_month: list[dict[str, Any]] = field(default_factory=list)
    return_distribution: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_signals": self.total_signals,
            "total_days": self.total_days,
            "total_stocks": self.total_stocks,
            "avg_signals_per_day": round(self.avg_signals_per_day, 2),
            "win_rate_5d": round(self.win_rate_5d, 4),
            "avg_return_5d": round(self.avg_return_5d, 6),
            "median_return_5d": round(self.median_return_5d, 6),
            "win_rate_10d": round(self.win_rate_10d, 4),
            "avg_return_10d": round(self.avg_return_10d, 6),
            "median_return_10d": round(self.median_return_10d, 6),
            "win_rate_20d": round(self.win_rate_20d, 4),
            "avg_return_20d": round(self.avg_return_20d, 6),
            "sharpe_ratio": round(self.sharpe_ratio, 4),
            "max_drawdown": round(self.max_drawdown, 4),
            "profit_factor": round(self.profit_factor, 4) if self.profit_factor != float("inf") else "inf",
            "by_buy_type": self.by_buy_type,
            "by_score_decile": self.by_score_decile,
            "by_month": self.by_month,
            "return_distribution": self.return_distribution,
        }


def compute_metrics(
    candidates: Sequence[Any],
    kline_data: Mapping[str, Any] | None = None,
) -> BacktestMetrics:
    """Compute aggregate backtest metrics from a list of candidates.

    Each candidate should be a BacktestCandidate (or any object/struct with
    the attributes: ``score``, ``buy_type``, ``scan_date``,
    ``fwd_return_5d``, ``fwd_return_10d``, ``fwd_return_20d``).

    Parameters
    ----------
    candidates : list
        Signal candidates produced by the backtest engine.
    kline_data : dict, optional
        Reserved for future per-symbol context (not currently used).

    Returns
    -------
    BacktestMetrics
    """
    _ = kline_data  # reserved for future use
    items = list(candidates)
    m = BacktestMetrics()

    if not items:
        return m

    m.total_signals = len(items)

    # Unique days & symbols
    m.total_days = len({getattr(c, "scan_date", "") for c in items})
    m.total_stocks = len({getattr(c, "symbol", "") for c in items})
    m.avg_signals_per_day = m.total_signals / max(1, m.total_days)

    # ---- forward returns ----
    ret5 = [getattr(c, "fwd_return_5d", None) for c in items]
    ret5_clean = [r for r in ret5 if r is not None]
    if ret5_clean:
        m.win_rate_5d = _win_rate(ret5_clean)
        m.avg_return_5d = _safe_mean(ret5_clean)
        m.median_return_5d = _safe_median(ret5_clean)
        m.sharpe_ratio = _annualized_sharpe(ret5_clean, 5)
        m.profit_factor = _profit_factor(ret5_clean)
        m.max_drawdown = _max_drawdown(ret5_clean)

    ret10 = [getattr(c, "fwd_return_10d", None) for c in items]
    ret10_clean = [r for r in ret10 if r is not None]
    if ret10_clean:
        m.win_rate_10d = _win_rate(ret10_clean)
        m.avg_return_10d = _safe_mean(ret10_clean)
        m.median_return_10d = _safe_median(ret10_clean)

    ret20 = [getattr(c, "fwd_return_20d", None) for c in items]
    ret20_clean = [r for r in ret20 if r is not None]
    if ret20_clean:
        m.win_rate_20d = _win_rate(ret20_clean)
        m.avg_return_20d = _safe_mean(ret20_clean)

    # ---- by buy type ----
    bt_groups: dict[str, list[float]] = defaultdict(list)
    for c in items:
        r = getattr(c, "fwd_return_5d", None)
        if r is not None:
            bt_groups[getattr(c, "buy_type", "UNKNOWN")].append(r)
    for bt, rets in sorted(bt_groups.items()):
        m.by_buy_type[bt] = {
            "count": len(rets),
            "avg_return_5d": round(_safe_mean(rets), 6),
            "win_rate_5d": round(_win_rate(rets), 4),
            "median_return_5d": round(_safe_median(rets), 6),
        }

    # ---- by score decile ----
    score_pairs = [
        (float(getattr(c, "score", 0.0)), getattr(c, "fwd_return_5d", 0.0) or 0.0)
        for c in items
        if getattr(c, "fwd_return_5d", None) is not None
    ]
    m.by_score_decile = _bucket_decile(score_pairs)

    # ---- by month ----
    month_groups: dict[str, list[float]] = defaultdict(list)
    for c in items:
        date_str = getattr(c, "scan_date", "")
        if len(date_str) >= 7:
            month = date_str[:7]
            r = getattr(c, "fwd_return_5d", None)
            if r is not None:
                month_groups[month].append(r)
    for month in sorted(month_groups):
        rets = month_groups[month]
        m.by_month.append(
            {
                "month": month,
                "signal_count": len(rets),
                "avg_return_5d": round(_safe_mean(rets), 6),
                "win_rate_5d": round(_win_rate(rets), 4),
            }
        )

    # ---- return distribution ----
    buckets: dict[str, int] = defaultdict(int)
    for c in items:
        r = getattr(c, "fwd_return_5d", None)
        if r is None:
            buckets["N/A"] += 1
        elif r <= -0.10:
            buckets["<= -10%"] += 1
        elif r <= -0.05:
            buckets["-10% ~ -5%"] += 1
        elif r <= -0.02:
            buckets["-5% ~ -2%"] += 1
        elif r <= 0.0:
            buckets["-2% ~ 0%"] += 1
        elif r <= 0.02:
            buckets["0% ~ 2%"] += 1
        elif r <= 0.05:
            buckets["2% ~ 5%"] += 1
        elif r <= 0.10:
            buckets["5% ~ 10%"] += 1
        else:
            buckets["> 10%"] += 1
    m.return_distribution = dict(buckets)

    return m
