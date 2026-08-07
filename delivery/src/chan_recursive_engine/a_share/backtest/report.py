from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from .engine import BacktestCandidate, BacktestResult

_CSV_COLUMNS = [
    "symbol",
    "name",
    "scan_date",
    "buy_type",
    "score",
    "entry_price",
    "anchor_price",
    "fwd_return_1d",
    "fwd_return_3d",
    "fwd_return_5d",
    "fwd_return_10d",
    "fwd_return_20d",
]


def _write_candidates_csv(candidates: Sequence[BacktestCandidate], path: str | Path) -> None:
    filepath = Path(path)
    filepath.parent.mkdir(parents=True, exist_ok=True)
    with filepath.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for c in candidates:
            writer.writerow(c.to_dict())


def _html_header(title: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ font-family: -apple-system, 'Microsoft YaHei', sans-serif; margin: 0; padding: 24px; background: #f5f6fa; color: #2d3436; }}
  .container {{ max-width: 960px; margin: 0 auto; }}
  h1 {{ font-size: 24px; margin: 0 0 8px; }}
  .subtitle {{ color: #636e72; font-size: 14px; margin-bottom: 24px; }}
  .card {{ background: #fff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,.08); padding: 20px; margin-bottom: 20px; }}
  .card h2 {{ font-size: 16px; margin: 0 0 16px; padding-bottom: 8px; border-bottom: 2px solid #6c5ce7; color: #6c5ce7; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }}
  .kpi {{ background: #f8f9fd; border-radius: 6px; padding: 14px; text-align: center; }}
  .kpi .value {{ font-size: 22px; font-weight: 700; color: #6c5ce7; }}
  .kpi .label {{ font-size: 12px; color: #636e72; margin-top: 4px; }}
  .kpi.positive .value {{ color: #00b894; }}
  .kpi.negative .value {{ color: #d63031; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 8px 10px; text-align: left; border-bottom: 1px solid #eee; }}
  th {{ background: #f8f9fd; font-weight: 600; color: #636e72; }}
  tr:hover {{ background: #f8f9fd; }}
  .bar {{ display: inline-block; height: 8px; border-radius: 4px; background: #6c5ce7; vertical-align: middle; }}
  .bar-bg {{ display: inline-block; width: 200px; height: 8px; border-radius: 4px; background: #eee; vertical-align: middle; margin: 0 8px; }}
  .footer {{ text-align: center; color: #b2bec3; font-size: 12px; margin-top: 24px; }}
</style>
</head>
<body>
<div class="container">
<h1>{title}</h1>
<p class="subtitle">Generated {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
"""


def _html_footer() -> str:
    return '<div class="footer">A-Share Backtest Report</div>\n</div>\n</body>\n</html>'


def _html_kpi_card(metrics: Any) -> str:
    m = metrics
    sharpe_class = "positive" if m.sharpe_ratio > 0 else "negative"
    wr5_class = "positive" if m.win_rate_5d >= 0.5 else "negative"

    return f"""<div class="card">
<h2>Summary</h2>
<div class="kpi-grid">
  <div class="kpi"><div class="value">{m.total_signals:,}</div><div class="label">Total Signals</div></div>
  <div class="kpi"><div class="value">{m.total_days:,}</div><div class="label">Trading Days</div></div>
  <div class="kpi"><div class="value">{m.avg_signals_per_day:.1f}</div><div class="label">Avg Signals / Day</div></div>
  <div class="kpi {wr5_class}"><div class="value">{m.win_rate_5d:.1%}</div><div class="label">Win Rate (5d)</div></div>
  <div class="kpi"><div class="value">{m.avg_return_5d:.2%}</div><div class="label">Avg Return (5d)</div></div>
  <div class="kpi {sharpe_class}"><div class="value">{m.sharpe_ratio:.2f}</div><div class="label">Sharpe (5d ann.)</div></div>
  <div class="kpi"><div class="value">{m.win_rate_10d:.1%}</div><div class="label">Win Rate (10d)</div></div>
  <div class="kpi"><div class="value">{m.avg_return_10d:.2%}</div><div class="label">Avg Return (10d)</div></div>
  <div class="kpi"><div class="value">{m.win_rate_20d:.1%}</div><div class="label">Win Rate (20d)</div></div>
  <div class="kpi"><div class="value">{m.avg_return_20d:.2%}</div><div class="label">Avg Return (20d)</div></div>
  <div class="kpi"><div class="value">{m.max_drawdown:.2%}</div><div class="label">Max Drawdown</div></div>
  <div class="kpi"><div class="value">{m.profit_factor:.2f}</div><div class="label">Profit Factor</div></div>
</div>
</div>"""


def _html_buy_type_table(by_buy_type: dict[str, dict[str, Any]]) -> str:
    if not by_buy_type:
        return ""
    rows = ""
    for bt, stats in sorted(by_buy_type.items()):
        count = stats.get("count", 0)
        avg = stats.get("avg_return_5d", 0)
        wr = stats.get("win_rate_5d", 0)
        max_count = max(s["count"] for s in by_buy_type.values()) or 1
        bar_w = int(count / max_count * 200)
        rows += (
            f"<tr><td>{bt}</td><td>{count}</td>"
            f"<td><span class='bar-bg'><span class='bar' style='width:{bar_w}px'></span></span></td>"
            f"<td>{avg:.2%}</td><td>{wr:.1%}</td></tr>"
        )
    return f"""<div class="card">
<h2>By Signal Type</h2>
<table><thead><tr><th>Type</th><th>Count</th><th></th><th>Avg Return (5d)</th><th>Win Rate (5d)</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def _html_score_decile_table(by_score_decile: dict[str, dict[str, Any]]) -> str:
    if not by_score_decile:
        return ""
    rows = ""
    for dec in sorted(by_score_decile):
        stats = by_score_decile[dec]
        rows += (
            f"<tr><td>{dec}</td><td>{stats.get('count', 0)}</td>"
            f"<td>{stats.get('score_min', 0):.1f} – {stats.get('score_max', 0):.1f}</td>"
            f"<td>{stats.get('avg_return_5d', 0):.2%}</td>"
            f"<td>{stats.get('win_rate_5d', 0):.1%}</td></tr>"
        )
    return f"""<div class="card">
<h2>By Score Decile</h2>
<table><thead><tr><th>Decile</th><th>Count</th><th>Score Range</th><th>Avg Return (5d)</th><th>Win Rate (5d)</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def _html_monthly_table(by_month: list[dict[str, Any]]) -> str:
    if not by_month:
        return ""
    rows = ""
    for entry in by_month:
        rows += (
            f"<tr><td>{entry['month']}</td><td>{entry['signal_count']}</td>"
            f"<td>{entry['avg_return_5d']:.2%}</td><td>{entry['win_rate_5d']:.1%}</td></tr>"
        )
    return f"""<div class="card">
<h2>Monthly Summary</h2>
<table><thead><tr><th>Month</th><th>Signals</th><th>Avg Return (5d)</th><th>Win Rate (5d)</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def _html_distribution_table(dist: dict[str, int]) -> str:
    if not dist:
        return ""
    total = sum(dist.values()) or 1
    rows = ""
    for bucket in [
        "<= -10%", "-10% ~ -5%", "-5% ~ -2%", "-2% ~ 0%",
        "0% ~ 2%", "2% ~ 5%", "5% ~ 10%", "> 10%", "N/A",
    ]:
        cnt = dist.get(bucket, 0)
        pct = cnt / total * 100
        rows += (
            f"<tr><td>{bucket}</td><td>{cnt}</td>"
            f"<td><span class='bar-bg'><span class='bar' style='width:{int(pct * 2)}px'></span></span></td>"
            f"<td>{pct:.1f}%</td></tr>"
        )
    return f"""<div class="card">
<h2>Return Distribution (5d)</h2>
<table><thead><tr><th>Bucket</th><th>Count</th><th></th><th>Percentage</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def _html_config_summary(config: dict[str, Any]) -> str:
    display_keys = [
        "base_level", "start_date", "end_date", "step_days",
        "min_kline_count", "max_depth", "recursive_refinement_enabled",
    ]
    rows = ""
    for k in display_keys:
        if k in config:
            rows += f"<tr><td>{k}</td><td>{config[k]}</td></tr>"
    rows += f"<tr><td>cache_root</td><td>{config.get('cache_root', '-')}</td></tr>"
    universe = config.get("universe")
    if isinstance(universe, list):
        rows += f"<tr><td>universe_size</td><td>{len(universe)} stocks</td></tr>"
    elif isinstance(universe, str):
        rows += f"<tr><td>universe</td><td>{universe}</td></tr>"
    return f"""<div class="card">
<h2>Configuration</h2>
<table><thead><tr><th>Parameter</th><th>Value</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def generate_backtest_report(
    result: BacktestResult,
    output_dir: str,
) -> dict[str, str]:
    """Write a CSV + HTML backtest summary to *output_dir*.

    Parameters
    ----------
    result : BacktestResult
        The populated result returned by ``BacktestEngine.run()``.
    output_dir : str
        Directory to write output files into.  Created if missing.

    Returns
    -------
    dict[str, str]
        Mapping of ``{"csv": <path>, "html": <path>}``.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    # ---- CSV ----
    csv_path = out / "backtest_candidates.csv"
    _write_candidates_csv(result.candidates, csv_path)

    # ---- HTML ----
    html_parts: list[str] = [_html_header("A-Share Chan Backtest Report")]

    if result.metrics:
        html_parts.append(_html_kpi_card(result.metrics))
        html_parts.append(_html_buy_type_table(result.metrics.by_buy_type))
        html_parts.append(_html_score_decile_table(result.metrics.by_score_decile))
        html_parts.append(_html_monthly_table(result.metrics.by_month))
        html_parts.append(_html_distribution_table(result.metrics.return_distribution))

    html_parts.append(_html_config_summary(result.config))

    if result.errors:
        error_rows = "".join(
            f"<tr><td>{e['date']}</td><td>{e['error']}</td></tr>"
            for e in result.errors[:20]
        )
        html_parts.append(
            f"""<div class="card"><h2>Errors</h2>
<table><thead><tr><th>Date</th><th>Error</th></tr></thead>
<tbody>{error_rows}</tbody></table></div>"""
        )

    html_parts.append(_html_footer())

    html_path = out / "backtest_report.html"
    html_path.write_text("".join(html_parts), encoding="utf-8")

    return {"csv": str(csv_path.resolve()), "html": str(html_path.resolve())}
