from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402
add_project_paths()
sys.path.insert(0, str(ENGINE))

from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: E402
    rescan_l0_centers_within_preliminary_trends,
)


OUT = ROOT / "artifacts" / "l0_trend_visualization"
BASELINE = OUT / "l0_stateful_center_preliminary_trends_500.json"
JSON_OUT = OUT / "l0_parent_internal_centers_500.json"
HTML_OUT = OUT / "l0_parent_internal_centers_500.html"


def render(payload: dict) -> str:
    segments = payload["segments"]
    centers = payload["centers"]
    parents = payload["preliminary_trends"]
    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    width, height = max(1800, len(segments) * 17), 900
    ml, mr, mt, mb = 55, 35, 35, 55
    xmin, xmax = min(xs) - 1, max(xs)
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.08 or 1
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + (value - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - value) / (ymax - ymin or 1) * (height - mt - mb)

    parts = [
        "<!doctype html><html><head><meta charset='utf-8'><title>父走势内部三段中枢</title>",
        "<style>body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei'}"
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617dd;border:1px solid #475569;padding:8px 12px;border-radius:7px}"
        ".label{font-size:11px;font-weight:bold}</style></head><body>",
        f"<div class='info'>冻结父走势：{len(parents)}｜内部中枢：{len(centers)}｜规则：连续3根重叠，首根与父走势实际首根反向</div>",
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]
    for parent in parents:
        x1, x2 = sx(float(parent["start_point_pos"])), sx(float(parent["end_point_pos"]))
        y1, y2 = sy(float(parent["start_price"])), sy(float(parent["end_price"]))
        color = "#22d3ee" if parent["direction"] == "up" else "#64748b"
        parts.append(f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' stroke='{color}' stroke-width='3' stroke-dasharray='8 7' opacity='.75'/>")
        parts.append(f"<text x='{x1+3}' y='{y1-7}' fill='{color}' class='label'>T{parent['normalized_trend_id']}</text>")
    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(f"<line x1='{sx(idx-1)}' y1='{sy(float(seg['p1']))}' x2='{sx(idx)}' y2='{sy(float(seg['p2']))}' stroke='{color}' stroke-width='2.1'/>")
    for center in centers:
        x1, x2 = sx(int(center["start_seg_idx"]) - 1), sx(int(center["end_seg_idx"]))
        top, bottom = sy(float(center["zg"])), sy(float(center["zd"]))
        color = "#facc15" if int(center["segment_count"]) < 9 else "#fb7185"
        parts.append(f"<rect x='{x1}' y='{top}' width='{x2-x1}' height='{bottom-top}' fill='{color}33' stroke='{color}' stroke-width='1.6'/>")
        parts.append(f"<text x='{x1+2}' y='{top-4}' fill='{color}' class='label'>T{center['parent_trend_id']} C{center['local_center_id']} ({center['segment_count']})</text>")
    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    payload = rescan_l0_centers_within_preliminary_trends(
        baseline["segments"],
        baseline["preliminary_trends"],
        core_segment_count=3,
    )
    payload["rules"]["parent_boundary"] = "frozen_read_only"
    payload["preliminary_trends"] = baseline["preliminary_trends"]
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"parents={payload['parent_trend_count']} centers={payload['center_count']}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
