from __future__ import annotations

import csv
import html
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from chan_recursive_engine.analysis.json_builders import build_stock_signals_payload

from .models import BuyPointCandidate, SymbolScanResult


REPORT_FIELDS = [
    "rank",
    "symbol",
    "name",
    "score",
    "buy_type",
    "buy_label",
    "priority",
    "status",
    "anchor_time",
    "anchor_price",
    "latest_price",
    "entry_zone_low",
    "entry_zone_high",
    "invalid_price",
    "target_reference",
    "l2_direction",
    "l1_structure",
    "l0_confirmation",
    "entry_action",
    "entry_label",
    "signal_bucket",
    "scope",
    "parent_l2_idx",
    "reason",
    "generated_at",
]


def _candidate_rows(candidates: Iterable[BuyPointCandidate], *, generated_at: str = "") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in candidates:
        payload = item.to_dict()
        if generated_at:
            payload["generated_at"] = generated_at
        rows.append({field: payload.get(field, "") for field in REPORT_FIELDS})
    return rows


def write_candidates_csv(
    candidates: Iterable[BuyPointCandidate],
    path: str | Path,
    *,
    generated_at: str = "",
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    rows = _candidate_rows(candidates, generated_at=generated_at)
    with file_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return file_path


def write_candidates_json(
    *,
    candidates: Iterable[BuyPointCandidate],
    results: Iterable[SymbolScanResult] | None,
    path: str | Path,
    meta: Mapping[str, Any] | None = None,
    generated_at: str = "",
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    generated_at_text = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    candidate_rows = []
    for item in candidates:
        payload = item.to_dict()
        payload["generated_at"] = generated_at_text
        candidate_rows.append(payload)
    payload = {
        "kind": "a_share_daily_recommendation",
        "generated_at": generated_at_text,
        "meta": dict(meta or {}),
        "candidate_count": int(len(candidate_rows)),
        "candidates": candidate_rows,
        "results": [item.to_dict() for item in list(results or [])],
    }
    file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file_path


def summarize_results(results: Iterable[SymbolScanResult]) -> dict[str, Any]:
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


def write_scan_summary(
    *,
    candidates: Iterable[BuyPointCandidate],
    results: Iterable[SymbolScanResult],
    path: str | Path,
    meta: Mapping[str, Any] | None = None,
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    result_rows = list(results)
    candidate_rows = list(candidates)
    payload = {
        "kind": "a_share_daily_scan_summary",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "meta": dict(meta or {}),
        "summary": summarize_results(result_rows),
        "selected_candidate_count": int(len(candidate_rows)),
        "top_candidates": [item.to_dict() for item in candidate_rows[:10]],
    }
    file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file_path


def write_failures_csv(results: Iterable[SymbolScanResult], path: str | Path) -> Path:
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


def render_candidates_html(candidates: Iterable[BuyPointCandidate], *, title: str, generated_at: str = "") -> str:
    rows = _candidate_rows(candidates, generated_at=generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    parts: list[str] = []
    parts.append("<!doctype html><html><head><meta charset='utf-8'>")
    parts.append(f"<title>{html.escape(title)}</title>")
    parts.append(
        "<style>"
        "body{font-family:Arial,'Microsoft YaHei',sans-serif;margin:24px;background:#f8fafc;color:#0f172a;}"
        "table{border-collapse:collapse;width:100%;background:white;box-shadow:0 2px 10px rgba(15,23,42,.08);}"
        "th,td{border-bottom:1px solid #e2e8f0;padding:8px 10px;font-size:13px;text-align:left;}"
        "th{background:#0f172a;color:white;position:sticky;top:0;}"
        ".score{font-weight:700;color:#b45309;}"
        ".tag{display:inline-block;padding:2px 7px;border-radius:999px;background:#dbeafe;color:#1d4ed8;}"
        "</style></head><body>"
    )
    parts.append(f"<h1>{html.escape(title)}</h1>")
    parts.append(f"<p>候选数量：{len(rows)}｜口径：候选+风控，不是确定性预测</p>")
    parts.append("<table><thead><tr>")
    for field in REPORT_FIELDS:
        parts.append(f"<th>{html.escape(field)}</th>")
    parts.append("</tr></thead><tbody>")
    for row in rows:
        parts.append("<tr>")
        for field in REPORT_FIELDS:
            value = row.get(field, "")
            css = "score" if field == "score" else "tag" if field == "buy_label" else ""
            class_attr = f" class='{css}'" if css else ""
            parts.append(f"<td{class_attr}>{html.escape(str(value))}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table></body></html>")
    return "".join(parts)


def write_candidates_html(
    candidates: Iterable[BuyPointCandidate],
    path: str | Path,
    *,
    title: str,
    generated_at: str = "",
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(render_candidates_html(candidates, title=title, generated_at=generated_at), encoding="utf-8")
    return file_path


def _safe_file_part(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[^0-9A-Za-z._-]+", "_", text)
    return text or "unknown"


def write_stock_bsp_flow_files(
    *,
    candidates: Iterable[BuyPointCandidate],
    root: str | Path,
) -> Path:
    root_path = Path(root)
    flow_dir = root_path / "stock_bsp_flow"
    flow_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    for item in candidates:
        payload = dict((item.evidence or {}).get("stock_bsp_flow") or {})
        if not payload:
            continue
        key = str(item.symbol)
        if key in written:
            continue
        file_path = flow_dir / f"{_safe_file_part(item.symbol)}_bsp_flow.json"
        file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        written[key] = str(file_path)
    manifest_path = flow_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "kind": "a_share_stock_bsp_flow_manifest",
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "flow_count": int(len(written)),
                "files": written,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return manifest_path



def write_stock_signals_json(
    *,
    results: Iterable[SymbolScanResult],
    path: str | Path,
    base_level: str = "",
) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    payloads = []
    for result in results:
        payloads.append(
            build_stock_signals_payload(
                symbol=result.symbol,
                name=result.name,
                base_level=base_level,
                candidates=[candidate.to_dict() for candidate in result.candidates],
                diagnostics=result.diagnostics,
            )
        )
    file_path.write_text(
        json.dumps(
            {
                "schema_version": "stock_signals_manifest_v1",
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "symbol_count": int(len(payloads)),
                "items": payloads,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return file_path

def write_daily_reports(
    *,
    candidates: list[BuyPointCandidate],
    results: list[SymbolScanResult],
    output_dir: str | Path,
    trade_date: str,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    root = Path(output_dir) / str(trade_date)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    csv_path = write_candidates_csv(candidates, root / "daily_candidates.csv", generated_at=generated_at)
    results_rows = list(results)
    json_path = write_candidates_json(
        candidates=candidates,
        results=results_rows,
        path=root / "daily_candidates.json",
        meta=meta,
        generated_at=generated_at,
    )
    html_path = write_candidates_html(
        candidates,
        root / "daily_candidates.html",
        title=f"沪深每日买点候选 {trade_date}",
        generated_at=generated_at,
    )
    summary_path = write_scan_summary(
        candidates=candidates,
        results=results_rows,
        path=root / "scan_summary.json",
        meta=meta,
    )
    failures_path = write_failures_csv(results_rows, root / "scan_failures.csv")
    bsp_flow_manifest_path = write_stock_bsp_flow_files(candidates=candidates, root=root)
    stock_signals_path = write_stock_signals_json(
        results=results_rows,
        path=root / "stock_signals.json",
        base_level=str(dict(meta or {}).get("base_level") or ""),
    )
    return {
        "csv": str(csv_path),
        "json": str(json_path),
        "html": str(html_path),
        "summary": str(summary_path),
        "failures": str(failures_path),
        "bsp_flow_manifest": str(bsp_flow_manifest_path),
        "stock_signals": str(stock_signals_path),
    }
