from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Render per-level side-path anomalies with local segment context."""


import argparse
import json
from html import escape
from pathlib import Path


def render(bundle: dict) -> str:
    entries = {str(row["level"]): row for row in bundle["analysis_report"]["levels"]}
    cards: list[str] = []
    for anomaly in bundle.get("anomalies") or []:
        level = str(anomaly["level"])
        entry = entries[level]
        segments = [dict(row) for row in entry["payload"].get("segments") or []]
        by_idx = {int(row["idx"]): row for row in segments}
        start, end = int(anomaly["start_seg_idx"]), int(anomaly["end_seg_idx"])
        left, right = max(1, start - 4), min(len(segments), end + 4)
        rows = [by_idx[idx] for idx in range(left, right + 1) if idx in by_idx]
        width, height, ml, mr, mt, mb = max(700, len(rows) * 55), 300, 45, 30, 30, 38
        prices = [float(row["p1"]) for row in rows] + [float(row["p2"]) for row in rows]
        ymin, ymax = min(prices), max(prices)
        pad = (ymax - ymin) * 0.1 or 1.0
        ymin, ymax = ymin - pad, ymax + pad
        def sx(value: float) -> float:
            return ml + (value - (left - 1)) / (right - left + 1) * (width - ml - mr)
        def sy(value: float) -> float:
            return mt + (ymax - value) / (ymax - ymin) * (height - mt - mb)
        svg = [f"<svg width='{width}' height='{height}'><rect width='{width}' height='{height}' fill='#07111f'/>"]
        problem_rows = [by_idx[idx] for idx in range(start, end + 1) if idx in by_idx]
        plo = min(float(row["low"]) for row in problem_rows)
        phi = max(float(row["high"]) for row in problem_rows)
        svg.append(f"<rect x='{sx(start-1):.1f}' y='{sy(phi):.1f}' width='{sx(end)-sx(start-1):.1f}' height='{sy(plo)-sy(phi):.1f}' fill='#ef44442b' stroke='#fb7185' stroke-width='2'/>")
        for row in rows:
            idx = int(row["idx"])
            color = "#34d399" if float(row["p2"]) >= float(row["p1"]) else "#ff4d6d"
            svg.append(f"<line x1='{sx(idx-1):.1f}' y1='{sy(float(row['p1'])):.1f}' x2='{sx(idx):.1f}' y2='{sy(float(row['p2'])):.1f}' stroke='{color}' stroke-width='2'/>")
            svg.append(f"<text x='{sx(idx-.5):.1f}' y='{height-12}' fill='#94a3b8' text-anchor='middle' font-size='11'>{idx}</text>")
        first, last = by_idx[start], by_idx[end]
        svg.append(f"<line x1='{sx(start-1):.1f}' y1='{sy(float(first['p1'])):.1f}' x2='{sx(end):.1f}' y2='{sy(float(last['p2'])):.1f}' stroke='#fbbf24' stroke-width='4' stroke-dasharray='10 5'/>")
        svg.append("</svg>")
        cards.append(
            "<section><h2>"
            + escape(f"{level} {start}–{end} | {anomaly['scope']} | {', '.join(anomaly['issue_types'])}")
            + "</h2>" + "".join(svg) + "</section>"
        )
    gate = bundle["manifest"]["quality_gate"]
    return "".join([
        "<!doctype html><html><head><meta charset='utf-8'><style>",
        "body{margin:0;background:#020617;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}header{position:sticky;top:0;background:#020617ed;padding:12px 18px;border-bottom:1px solid #475569;z-index:2}section{padding:10px 16px;border-bottom:1px solid #1e293b;overflow:auto}h2{font-size:15px;color:#fda4af}</style></head><body>",
        f"<header>{escape(str(bundle.get('symbol')))} {escape(str(bundle.get('base_level')))} L0→L4 异常审计 | {escape(json.dumps(gate, ensure_ascii=False))}</header>",
        "".join(cards) if cards else "<section><h2>没有异常</h2></section>",
        "</body></html>",
    ])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sidepath-full", type=Path, required=True)
    parser.add_argument("--html-out", type=Path, required=True)
    args = parser.parse_args()
    bundle = json.loads(args.sidepath_full.read_text(encoding="utf-8"))
    args.html_out.parent.mkdir(parents=True, exist_ok=True)
    args.html_out.write_text(render(bundle), encoding="utf-8")
    print(f"anomalies={len(bundle.get('anomalies') or [])}")
    print(f"html={args.html_out}")


if __name__ == "__main__":
    main()
