from __future__ import annotations

import csv
import html
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .sell_models import SellPointCandidate, SellSymbolScanResult


SELL_REPORT_FIELDS = [
    "rank",
    "symbol",
    "name",
    "score",
    "sell_type",
    "sell_label",
    "priority",
    "status",
    "anchor_time",
    "anchor_price",
    "latest_price",
    "exit_zone_low",
    "exit_zone_high",
    "risk_price",
    "support_reference",
    "l2_direction",
    "l1_structure",
    "l0_confirmation",
    "entry_action",
    "entry_label",
    "reason",
]


def _candidate_rows(candidates: Iterable[SellPointCandidate]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in candidates:
        payload = item.to_dict()
        rows.append({field: payload.get(field, "") for field in SELL_REPORT_FIELDS})
    return rows


def write_sell_candidates_csv(candidates: Iterable[SellPointCandidate], path: str | Path) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    rows = _candidate_rows(candidates)
    with file_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SELL_REPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return file_path


def write_sell_candidates_json(
    *,
    candidates: Iterable[SellPointCandidate],
    results: Iterable[SellSymbolScanResult] | None,
    path: str | Path,
    meta: Mapping[str, Any] | None = None,
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    candidate_rows = [item.to_dict() for item in candidates]
    payload = {
        "kind": "a_share_daily_sell_scan",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "meta": dict(meta or {}),
        "candidate_count": int(len(candidate_rows)),
        "candidates": candidate_rows,
        "results": [item.to_dict() for item in list(results or [])],
    }
    file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file_path


def summarize_sell_results(results: Iterable[SellSymbolScanResult]) -> dict[str, Any]:
    rows = list(results)
    reason_counter = Counter(str(item.reason or "") for item in rows if not item.ok)
    return {
        "symbol_count": int(len(rows)),
        "success_count": int(sum(1 for item in rows if item.ok)),
        "failure_count": int(sum(1 for item in rows if not item.ok)),
        "candidate_symbol_count": int(sum(1 for item in rows if item.candidate_count > 0)),
        "candidate_count": int(sum(item.candidate_count for item in rows)),
        "failure_reasons": dict(reason_counter),
    }


def write_sell_scan_summary(
    *,
    candidates: Iterable[SellPointCandidate],
    results: Iterable[SellSymbolScanResult],
    path: str | Path,
    meta: Mapping[str, Any] | None = None,
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    result_rows = list(results)
    candidate_rows = list(candidates)
    payload = {
        "kind": "a_share_daily_sell_scan_summary",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "meta": dict(meta or {}),
        "summary": summarize_sell_results(result_rows),
        "selected_candidate_count": int(len(candidate_rows)),
        "top_candidates": [item.to_dict() for item in candidate_rows[:10]],
    }
    file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file_path


def write_sell_failures_csv(results: Iterable[SellSymbolScanResult], path: str | Path) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["symbol", "name", "reason", "diagnostics"]
    rows = [
        {
            "symbol": item.symbol,
            "name": item.name,
            "reason": item.reason,
            "diagnostics": json.dumps(item.diagnostics, ensure_ascii=False),
        }
        for item in results
        if not item.ok
    ]
    with file_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return file_path


def render_sell_candidates_html(candidates: Iterable[SellPointCandidate], *, title: str) -> str:
    rows = _candidate_rows(candidates)
    parts: list[str] = []
    parts.append("<!doctype html><html><head><meta charset='utf-8'>")
    parts.append(f"<title>{html.escape(title)}</title>")
    parts.append(
        "<style>"
        "body{font-family:Arial,'Microsoft YaHei',sans-serif;margin:24px;background:#f8fafc;color:#0f172a;}"
        "table{border-collapse:collapse;width:100%;background:white;box-shadow:0 2px 10px rgba(15,23,42,.08);}"
        "th,td{border-bottom:1px solid #e2e8f0;padding:8px 10px;font-size:13px;text-align:left;}"
        "th{background:#450a0a;color:white;position:sticky;top:0;}"
        ".score{font-weight:700;color:#b91c1c;}"
        ".tag{display:inline-block;padding:2px 7px;border-radius:999px;background:#fee2e2;color:#991b1b;}"
        "</style></head><body>"
    )
    parts.append(f"<h1>{html.escape(title)}</h1>")
    parts.append(f"<p>候选数量：{len(rows)}</p>")
    parts.append("<table><thead><tr>")
    for field in SELL_REPORT_FIELDS:
        parts.append(f"<th>{html.escape(field)}</th>")
    parts.append("</tr></thead><tbody>")
    for row in rows:
        parts.append("<tr>")
        for field in SELL_REPORT_FIELDS:
            value = row.get(field, "")
            css = "score" if field == "score" else "tag" if field == "sell_label" else ""
            class_attr = f" class='{css}'" if css else ""
            parts.append(f"<td{class_attr}>{html.escape(str(value))}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table></body></html>")
    return "".join(parts)


def write_sell_candidates_html(candidates: Iterable[SellPointCandidate], path: str | Path, *, title: str) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(render_sell_candidates_html(candidates, title=title), encoding="utf-8")
    return file_path


def write_daily_sell_reports(
    *,
    candidates: list[SellPointCandidate],
    results: list[SellSymbolScanResult],
    output_dir: str | Path,
    trade_date: str,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    root = Path(output_dir) / str(trade_date)
    csv_path = write_sell_candidates_csv(candidates, root / "daily_sell_candidates.csv")
    results_rows = list(results)
    json_path = write_sell_candidates_json(
        candidates=candidates,
        results=results_rows,
        path=root / "daily_sell_candidates.json",
        meta=meta,
    )
    html_path = write_sell_candidates_html(
        candidates,
        root / "daily_sell_candidates.html",
        title=f"沪深每日卖点候选 {trade_date}",
    )
    summary_path = write_sell_scan_summary(
        candidates=candidates,
        results=results_rows,
        path=root / "sell_scan_summary.json",
        meta=meta,
    )
    failures_path = write_sell_failures_csv(results_rows, root / "sell_scan_failures.csv")
    return {
        "csv": str(csv_path),
        "json": str(json_path),
        "html": str(html_path),
        "summary": str(summary_path),
        "failures": str(failures_path),
    }
