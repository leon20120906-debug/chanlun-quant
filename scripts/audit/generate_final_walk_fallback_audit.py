from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Generate a read-only fallback audit for accepted L0 same-level walks."""


import argparse
import json
import sys
from html import escape
from pathlib import Path


from _paths import REPO_ROOT as ROOT, add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks  # noqa: E402
from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks  # noqa: E402


OUT = ROOT / "artifacts" / "l0_trend_visualization"


def render(report: dict, title: str) -> str:
    segments = [dict(row) for row in report.get("segments") or []]
    audits = [dict(row) for row in report.get("unit_audits") or []]
    if not segments:
        raise ValueError("audit report has no segments")
    width, height = max(2400, len(segments) * 18), 760
    ml, mr, mt, mb = 65, 55, 100, 65
    xs = [int(row["idx"]) for row in segments]
    prices = [float(row["p1"]) for row in segments] + [float(row["p2"]) for row in segments]
    ymin, ymax = min(prices), max(prices)
    pad = (ymax - ymin) * 0.08 or 1.0
    ymin, ymax = ymin - pad, ymax + pad
    xmin, xmax = min(xs) - 1, max(xs)

    def sx(value: float) -> float:
        return ml + (float(value) - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - float(value)) / (ymax - ymin or 1) * (height - mt - mb)

    by_idx = {int(row["idx"]): row for row in segments}
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{escape(title)}</title>",
        "<style>body{margin:0;background:#030712;color:#e5e7eb;font-family:Arial,'Microsoft YaHei',sans-serif;overflow:auto}",
        ".info{position:sticky;left:0;top:0;z-index:5;width:max-content;max-width:95vw;background:#07111ff2;border:1px solid #64748b;border-radius:8px;padding:10px 14px;line-height:1.55;font-weight:700}",
        ".bad{color:#fb7185}.ok{color:#4ade80}.legend{font-weight:500;color:#cbd5e1}</style></head><body>",
        f"<div class='info'>{escape(title)} | 审计 {report['audited_walk_count']} 段 | <span class='ok'>通过 {report['pass_count']}</span> | <span class='bad'>失败 {report['fail_count']}</span><br>",
        f"问题：{escape(json.dumps(report.get('issue_counts') or {}, ensure_ascii=False))}<br>",
        "<span class='legend'>青/橙虚线=原有上涨/下跌走势；红框=待修走势；黄色框=A类≥9段中枢；粉框=B类GG/DD重叠涉及中枢；紫色竖线=当前非极值边界；绿色竖线=建议极值位置。只审计，不修改原结果。</span></div>",
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#030712'/>",
    ]
    for row in segments:
        idx = int(row["idx"])
        color = "#34d399" if float(row["p2"]) >= float(row["p1"]) else "#ff4d6d"
        parts.append(f"<line x1='{sx(idx-1):.2f}' y1='{sy(row['p1']):.2f}' x2='{sx(idx):.2f}' y2='{sy(row['p2']):.2f}' stroke='{color}' stroke-width='1.5' opacity='.9'/>")

    for unit in audits:
        if unit.get("status") == "pending":
            continue
        start, end = int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        first, last = by_idx.get(start), by_idx.get(end)
        if not first or not last:
            continue
        rows = [by_idx[i] for i in range(start, end + 1) if i in by_idx]
        lo, hi = min(float(r["low"]) for r in rows), max(float(r["high"]) for r in rows)
        if unit["status"] == "fail":
            parts.append(f"<rect x='{sx(start-1):.2f}' y='{sy(hi):.2f}' width='{sx(end)-sx(start-1):.2f}' height='{sy(lo)-sy(hi):.2f}' fill='#ef44441f' stroke='#ff334f' stroke-width='2.5' stroke-dasharray='8 5'/>")
        color = "#22d3ee" if unit.get("direction") == "up" else "#fb923c"
        parts.append(f"<line x1='{sx(start-1):.2f}' y1='{sy(first['p1']):.2f}' x2='{sx(end):.2f}' y2='{sy(last['p2']):.2f}' stroke='{color}' stroke-width='4.5' stroke-dasharray='12 6'/>")
        if unit["status"] == "fail":
            label = f"F{unit['final_unit_id']} " + ",".join(unit.get("issue_types") or [])
            parts.append(f"<text x='{sx(start-1)+4:.2f}' y='{max(112,sy(hi)-7):.2f}' fill='#ff6b81' font-size='13' font-weight='700'>{escape(label)}</text>")
        issues = set(unit.get("issue_types") or [])
        for center in unit.get("centers") or []:
            is_a = int(center.get("segment_count") or 0) >= 9
            is_b = "unresolved_upgrade_b_ggdd_overlap" in issues
            if not (is_a or is_b):
                continue
            cstart, cend = int(center["start_seg_idx"]), int(center["end_seg_idx"])
            top, bottom = float(center["gg"]), float(center["dd"])
            stroke, fill = ("#fde047", "#fde04724") if is_a else ("#f472b6", "#f472b624")
            parts.append(f"<rect x='{sx(cstart-1):.2f}' y='{sy(top):.2f}' width='{sx(cend)-sx(cstart-1):.2f}' height='{sy(bottom)-sy(top):.2f}' fill='{fill}' stroke='{stroke}' stroke-width='2'/>")
        endpoint = unit.get("endpoint_audit") or {}
        if endpoint.get("status") == "endpoint_extreme_violation":
            for idx, color, text_label in [(start,"#c084fc","当前起点"),(end,"#c084fc","当前终点"),(int(endpoint["suggested_start_extreme_seg_idx"]),"#4ade80","建议起极值"),(int(endpoint["suggested_end_extreme_seg_idx"]),"#4ade80","建议终极值")]:
                parts.append(f"<line x1='{sx(idx):.2f}' y1='{mt}' x2='{sx(idx):.2f}' y2='{height-mb}' stroke='{color}' stroke-width='2' stroke-dasharray='5 5' opacity='.9'/>")
                parts.append(f"<text x='{sx(idx)+3:.2f}' y='{height-mb+18:.2f}' fill='{color}' font-size='11'>{text_label} {idx}</text>")
    parts.extend(["</svg></body></html>"])
    return "".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--html-out", type=Path, required=True)
    parser.add_argument("--title", default="L0最终走势兜底审计")
    parser.add_argument("--apply-repair", action="store_true")
    args = parser.parse_args()
    payload = json.loads(args.input_json.read_text(encoding="utf-8"))
    before = json.dumps(payload.get("final_units") or [], ensure_ascii=False, sort_keys=True)
    result = repair_final_same_level_walks(payload) if args.apply_repair else None
    report = result["audit"] if result is not None else audit_final_same_level_walks(payload)
    after = json.dumps(payload.get("final_units") or [], ensure_ascii=False, sort_keys=True)
    if before != after:
        raise RuntimeError("read-only audit mutated accepted final_units")
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(result or report, ensure_ascii=False, indent=2), encoding="utf-8")
    args.html_out.write_text(render(report, args.title), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("pass_count", "fail_count", "pending_count", "issue_counts", "center_shapes")}, ensure_ascii=False))
    print(f"json={args.json_out}")
    print(f"html={args.html_out}")


if __name__ == "__main__":
    main()
