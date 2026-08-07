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
    split_l0_complex_internal_centers_by_fixed_edges,
)


OUT = ROOT / "artifacts" / "l0_trend_visualization"
SOURCE = OUT / "l0_parent_internal_centers_500.json"
JSON_OUT = OUT / "l0_complex_center_fine_splits_500.json"
HTML_OUT = OUT / "l0_complex_center_fine_splits_500.html"


PHASE_COLORS = {
    "below_zd": "#38bdf8",
    "inside_zd_zg": "#a3e635",
    "above_zg": "#fb7185",
    "span_zd_zg": "#facc15",
}


def _render_html(payload: dict) -> str:
    segments = payload["segments"]
    splits = payload["complex_center_splits"]
    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    width, height = max(1800, len(segments) * 17), 980
    ml, mr, mt, mb = 55, 35, 45, 70
    xmin, xmax = min(xs) - 1, max(xs)
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.08 or 1
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + (value - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - value) / (ymax - ymin or 1) * (height - mt - mb)

    parts = [
        "<!doctype html><html><head><meta charset='utf-8'><title>L0 complex center fine splits</title>",
        "<style>body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei'}"
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #475569;padding:8px 12px;border-radius:7px;line-height:1.55}"
        ".label{font-size:11px;font-weight:bold;paint-order:stroke;stroke:#020617;stroke-width:3px}</style></head><body>",
        f"<div class='info'>复杂中枢固定边界拆分｜source centers={payload['source_center_count']}｜complex={payload['complex_center_count']}｜fine blocks={payload['fine_block_count']}<br>"
        "规则：只读已固化父走势/内部中枢；segment_count≥9；按每根 seg 相对固定 ZD/ZG 的 below/inside/above/span 连续相位切分</div>",
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]
    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1)}' y1='{sy(float(seg['p1']))}' x2='{sx(idx)}' y2='{sy(float(seg['p2']))}' "
            f"stroke='{color}' stroke-width='1.8' opacity='.75'/>"
        )
    for split in splits:
        top, bottom = sy(float(split["zg"])), sy(float(split["zd"]))
        x1, x2 = sx(int(split["source_start_seg_idx"]) - 1), sx(int(split["source_end_seg_idx"]))
        parts.append(
            f"<rect x='{x1}' y='{top}' width='{x2-x1}' height='{bottom-top}' fill='#a855f710' "
            f"stroke='#c084fc' stroke-width='2' stroke-dasharray='8 6'/>"
        )
        parts.append(
            f"<text x='{x1+2}' y='{top-5}' fill='#e879f9' class='label'>C{split['center_id']} ({split['source_segment_count']})</text>"
        )
        band_y = bottom + 6
        band_h = 12
        for block in split["fine_blocks"]:
            bx1, bx2 = sx(int(block["start_seg_idx"]) - 1), sx(int(block["end_seg_idx"]))
            color = PHASE_COLORS.get(str(block["phase"]), "#e2e8f0")
            parts.append(
                f"<rect x='{bx1}' y='{band_y}' width='{max(1, bx2-bx1)}' height='{band_h}' fill='{color}' opacity='.72'/>"
            )
            if int(block["segment_count"]) >= 2:
                parts.append(
                    f"<text x='{bx1+1}' y='{band_y+band_h+11}' fill='{color}' class='label'>{block['block_id']}:{block['phase']}</text>"
                )
    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    payload = split_l0_complex_internal_centers_by_fixed_edges(source, min_segment_count=9)
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(_render_html(payload), encoding="utf-8")
    print(
        f"source_centers={payload['source_center_count']} "
        f"complex_centers={payload['complex_center_count']} "
        f"fine_blocks={payload['fine_block_count']}"
    )
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
