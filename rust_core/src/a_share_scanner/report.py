from __future__ import annotations

import csv
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence


REPORT_FIELDS = (
    "rank",
    "symbol",
    "name",
    "side",
    "side_label",
    "bsp_code",
    "bsp_label",
    "target_level",
    "candidate_bucket",
    "candidate_bucket_label",
    # Keep the lane in the fixed CSV contract as well as canonical JSON.  The
    # supervisor uses JSON as the authority, while this field makes the flat
    # projection auditable and prevents a lane from disappearing in transit.
    "analysis_lane",
    "analysis_state",
    "readiness_status",
    "trigger_status",
    "event_time",
    "event_price",
    "formal_bsp",
    "is_prospective",
    "event_id",
    "event_revision",
    "first_observed_trade_date",
    "first_observed_at",
    "observation_mode",
    "historical_claim_revision",
    "historical_rules_fingerprint",
    "official_engine",
    "bsp_rules_revision",
    "invalidation_price",
    "invalidation_rule",
)


def _atomic_write_text(path: Path, text: str, *, encoding: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding=encoding)
    temp.replace(path)
    return path


def _json(path: Path, value: Any) -> Path:
    return _atomic_write_text(
        path,
        json.dumps(value, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _flat_candidate(item: Mapping[str, Any]) -> dict[str, Any]:
    row = {field: item.get(field, "") for field in REPORT_FIELDS}
    invalidation = item.get("invalidation")
    invalidation_map = (
        dict(invalidation) if isinstance(invalidation, Mapping) else {}
    )
    row["invalidation_price"] = invalidation_map.get("price", "")
    row["invalidation_rule"] = invalidation_map.get("rule", "")
    return row


def _write_candidates_csv(
    path: Path,
    candidates: Sequence[Mapping[str, Any]],
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(REPORT_FIELDS))
        writer.writeheader()
        for item in candidates:
            writer.writerow(_flat_candidate(item))
    temp.replace(path)
    return path


def _write_failures_csv(
    path: Path,
    results: Sequence[Mapping[str, Any]],
) -> Path:
    fields = (
        "symbol",
        "name",
        "reason",
        "requested_trade_date",
        "market_data_date",
        "market_data_time",
        "kline_count",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields))
        writer.writeheader()
        for result in results:
            if result.get("ok") is True:
                continue
            writer.writerow({field: result.get(field, "") for field in fields})
    temp.replace(path)
    return path


def _latin(value: Any) -> str:
    return (
        "<span class='latin' lang='en'>"
        + html.escape(str(value))
        + "</span>"
    )


def _candidate_rows(candidates: Sequence[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for item in candidates:
        invalidation = item.get("invalidation")
        invalidation_map = (
            dict(invalidation) if isinstance(invalidation, Mapping) else {}
        )
        rows.append(
            "<tr>"
            f"<td>{_latin(item.get('rank', ''))}</td>"
            f"<td>{_latin(item.get('symbol', ''))}</td>"
            f"<td>{html.escape(str(item.get('name') or ''))}</td>"
            f"<td>{html.escape(str(item.get('side_label') or ''))}</td>"
            f"<td>{_latin(item.get('bsp_code', ''))} "
            f"{html.escape(str(item.get('bsp_label') or ''))}</td>"
            f"<td>{html.escape(str(item.get('candidate_bucket_label') or ''))}</td>"
             f"<td data-analysis-lane=\"{html.escape(str(item.get('analysis_lane') or ''), quote=True)}\">"
             f"{_latin(item.get('analysis_lane', ''))}</td>"
             f"<td>{_latin(item.get('analysis_state', ''))}</td>"
             f"<td>{_latin(item.get('readiness_status', ''))}</td>"
              f"<td>{_latin(item.get('first_observed_trade_date', ''))}</td>"
             f"<td>{_latin(item.get('event_time', ''))}</td>"
            f"<td>{_latin(item.get('event_price', ''))}</td>"
            f"<td>{_latin(invalidation_map.get('price', ''))}</td>"
            "</tr>"
        )
    if not rows:
        return "<tr><td colspan='13' class='empty'>本交易日没有符合正式规则的候选。</td></tr>"
    return "".join(rows)


def _build_html(
    *,
    trade_date: str,
    scan: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
) -> str:
    counts = dict(scan.get("counts") or {})
    lane_counts = dict(scan.get("analysis_lane_counts") or {})
    coverage = dict(scan.get("coverage") or {})
    historical_lanes = {"historical_morphology", "historical", "retrospective_bootstrap"}
    zone_defs = (
        ("historical_confirmed_buy", "historical confirmed buy"),
        ("historical_confirmed_sell", "historical confirmed sell"),
        ("current_confirmed_buy", "current confirmed buy"),
        ("current_confirmed_sell", "current confirmed sell"),
        ("current_watch_buy", "current watch buy"),
        ("current_watch_sell", "current watch sell"),
    )
    zone_counts = {name: 0 for name, _ in zone_defs}
    for candidate in candidates:
        lane = str(candidate.get("analysis_lane") or "").strip().lower()
        side = str(candidate.get("side") or "").strip().lower()
        bucket = str(candidate.get("candidate_bucket") or "watch").strip().lower()
        if lane in historical_lanes:
            zone = f"historical_confirmed_{side}"
        elif lane in {"current", "current_growth", "current_realtime", "current_prewatch", "causal", "online"}:
            zone = f"current_{bucket}_{side}"
        else:
            continue
        if zone in zone_counts:
            zone_counts[zone] += 1
    zone_sections = "".join(
        f'<section class="report-zone" data-zone="{html.escape(identifier, quote=True)}"><h2>{html.escape(label)}</h2><p>{zone_counts[identifier]}</p></section>'
        for identifier, label in zone_defs
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>沪深A股正式缠论买卖点扫描 {html.escape(trade_date)}</title>
<style>
body {{ font-family: KaiTi, "楷体", serif; margin: 28px; color: #1f2937; background: #f7f8fa; }}
.latin {{ font-family: "Times New Roman", serif; }}
h1, h2 {{ margin: 0 0 12px; }}
.meta, .warning {{ padding: 12px 16px; background: white; border-left: 4px solid #334155; margin: 12px 0; }}
.warning {{ border-left-color: #b45309; background: #fff7ed; }}
.cards {{ display: flex; gap: 12px; flex-wrap: wrap; margin: 16px 0; }}
.card {{ background: white; padding: 12px 16px; min-width: 145px; border: 1px solid #e5e7eb; }}
.report-zones {{ display: grid; grid-template-columns: repeat(3, minmax(160px, 1fr)); gap: 10px; margin: 16px 0; }}
.report-zone {{ background: white; border: 1px solid #e5e7eb; padding: 10px 14px; }}
.report-zone h2 {{ font-size: 1rem; margin: 0 0 6px; font-family: "Times New Roman", serif; }}
.report-zone p {{ margin: 0; font-family: "Times New Roman", serif; }}
table {{ width: 100%; border-collapse: collapse; background: white; }}
th, td {{ border: 1px solid #d1d5db; padding: 8px; text-align: left; vertical-align: top; }}
th {{ background: #e8edf3; }}
.empty {{ text-align: center; color: #64748b; }}
</style>
</head>
<body>
<h1>沪深A股正式缠论买卖点扫描</h1>
<div class="meta">
交易日：{_latin(trade_date)}｜正式结构引擎：{_latin(scan.get("official_engine", ""))}
｜规则版本：{_latin(scan.get("bsp_rules_revision", ""))}
</div>
<div class="warning">
本报告是正式规则事件与可撤销尾部观察的筛选，不是自动下单信号。历史二买/二卖按形态确认，
不要求区间套；当下二买/二卖仍须实时一类锚点和区间套确认，单次每日快照不回填实时锚点。
</div>
<div class="cards">
<div class="card">扫描股票<br>{_latin(scan.get("stock_count", 0))}</div>
<div class="card">成功 / 失败<br>{_latin(scan.get("success_count", 0))} / {_latin(scan.get("failure_count", 0))}</div>
<div class="card">历史形态 / 当下生长<br>{_latin(lane_counts.get("historical_morphology", 0))} / {_latin(lane_counts.get("current_growth", 0))}</div>
<div class="card">观察 / 预观察<br>{_latin(lane_counts.get("watch", 0))} / {_latin(lane_counts.get("prewatch", 0))}</div>
<div class="card">买点确认 / 观察<br>{_latin(counts.get("buy_confirmed", 0))} / {_latin(counts.get("buy_watch", 0))}</div>
<div class="card">卖点确认 / 观察<br>{_latin(counts.get("sell_confirmed", 0))} / {_latin(counts.get("sell_watch", 0))}</div>
</div>
<div class="report-zones">{zone_sections}</div>
<table>
<thead><tr>
<th>排名</th><th>代码</th><th>名称</th><th>方向</th><th>买卖点</th>
    <th>候选状态</th><th>分析通道</th><th>分析状态</th><th>就绪状态</th><th>首次观察交易日</th><th>事件时间</th><th>事件价</th><th>失效价</th>
</tr></thead>
<tbody>{_candidate_rows(candidates)}</tbody>
</table>
</body>
</html>
"""


def write_daily_reports(
    *,
    scan: Mapping[str, Any],
    output_dir: str | Path,
    trade_date: str,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    root = Path(output_dir)
    # Callers may pass either a dated parent or the per-day directory.  Avoid
    # silently producing ``.../<date>/<date>/`` in the latter case.
    if str(trade_date) not in root.parts:
        root = root / str(trade_date)
    root.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    historical_lanes = {"historical_morphology", "historical", "retrospective_bootstrap"}
    candidates = [
        dict(item)
        for item in (scan.get("candidates") or [])
        if isinstance(item, Mapping)
        and (
            str(item.get("analysis_lane") or "").strip().lower() not in historical_lanes
            or str(item.get("first_observed_trade_date") or "") == str(trade_date)
        )
    ]
    results = [
        dict(item)
        for item in (scan.get("results") or [])
        if isinstance(item, Mapping)
    ]
    candidate_payload = {
        "schema_version": "a_share_official_bsp_candidates_v2",
        "generated_at": generated_at,
        "trade_date": str(trade_date),
        "official_engine": str(scan.get("official_engine") or ""),
        "bsp_rules_revision": str(scan.get("bsp_rules_revision") or ""),
        "coverage": dict(scan.get("coverage") or {}),
        "analysis_lane_counts": dict(
            scan.get("analysis_lane_counts") or {}
        ),
        "counts": dict(scan.get("counts") or {}),
        "candidates": candidates,
    }
    summary = {
        key: value
        for key, value in dict(scan).items()
        if key not in {"candidates", "results"}
    }
    summary["generated_at"] = generated_at
    summary["meta"] = dict(meta or {})

    json_path = _json(root / "daily_candidates.json", candidate_payload)
    csv_path = _write_candidates_csv(root / "daily_candidates.csv", candidates)
    html_path = _atomic_write_text(
        root / "daily_candidates.html",
        _build_html(
            trade_date=str(trade_date),
            scan=scan,
            candidates=candidates,
        ),
        encoding="utf-8",
    )
    summary_path = _json(root / "scan_summary.json", summary)
    results_path = _json(root / "scan_results.json", results)
    failures_path = _write_failures_csv(root / "scan_failures.csv", results)
    return {
        "json": str(json_path),
        "csv": str(csv_path),
        "html": str(html_path),
        "summary": str(summary_path),
        "results": str(results_path),
        "failures": str(failures_path),
    }


__all__ = ["REPORT_FIELDS", "write_daily_reports"]
