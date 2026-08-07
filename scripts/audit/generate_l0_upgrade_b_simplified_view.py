from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "l0_trend_visualization"
SOURCE_JSON = OUT / "l0_upgrade_b_ggdd_overlap_audit_500.json"
HTML_OUT = OUT / "l0_upgrade_b_ggdd_overlap_simplified_500.html"


def render(payload: dict) -> str:
    """Render a low-clutter audit view.

    Visible layers:
    - raw L0 segments as context
    - frozen parent trend dashed lines as faint context
    - completed >=9seg complex-A split dashed lines
    - complex-B adjacent GG/DD overlap bands

    Hidden layers:
    - all per-unit GG/DD rectangles
    - all per-unit ZD/ZG core rectangles
    - large transitive complex-B group boxes
    """
    segments = [dict(row) for row in payload.get("segments") or []]
    units = [dict(row) for row in payload.get("post_a_units") or []]
    pairs = [dict(row) for row in payload.get("upgrade_b_pairs") or []]
    parents = [dict(row) for row in payload.get("preliminary_trends") or []]
    unit_by_id = {int(row["unit_id"]): row for row in units}
    segment_by_idx = {int(segment["idx"]): segment for segment in segments}

    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    for pair in pairs:
        ys.extend([float(pair["overlap_dd"]), float(pair["overlap_gg"])])
    width, height = max(2200, len(segments) * 18), 1040
    ml, mr, mt, mb = 58, 52, 56, 66
    xmin, xmax = min(xs) - 1, max(xs)
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.11 or 1
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + (value - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - value) / (ymax - ymin or 1) * (height - mt - mb)

    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0 post-A simplified B-overlap view</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:700}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"简化视图：A拆分虚线 + B重叠粉色带；"
            f"A拆分块={payload.get('upgrade_a_split_unit_count', 0)}，"
            f"跳过同A内部={payload.get('skipped_same_upgrade_a_split_pair_count', 0)}，"
            f"B pairs={payload.get('upgrade_b_pair_count', 0)}，"
            f"B groups={payload.get('upgrade_b_group_count', 0)}<br>"
            "隐藏：所有单元 GG/DD 框、ZD/ZG 框、复杂B大框；同一个A拆分内部不画B重叠；父走势和原始L0线段仅作淡背景"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    # Faint frozen parent trend context.
    for parent in parents:
        if parent.get("start_point_pos") is None or parent.get("end_point_pos") is None:
            continue
        x1, x2 = sx(float(parent["start_point_pos"])), sx(float(parent["end_point_pos"]))
        y1, y2 = sy(float(parent["start_price"])), sy(float(parent["end_price"]))
        color = "#22d3ee" if parent.get("direction") == "up" else "#64748b"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='2.0' stroke-dasharray='8 7' opacity='.22'/>"
        )

    # Raw L0 segments, muted but still readable.
    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='1.55' opacity='.80'/>"
        )

    # B overlap price bands. These are the only rectangles besides background.
    for pair in pairs:
        left = unit_by_id.get(int(pair["left_unit_id"]))
        right = unit_by_id.get(int(pair["right_unit_id"]))
        if left is None or right is None:
            continue
        x1 = sx(int(left["start_seg_idx"]) - 1)
        x2 = sx(int(right["end_seg_idx"]))
        y1, y2 = sy(float(pair["overlap_gg"])), sy(float(pair["overlap_dd"]))
        parts.append(
            f"<rect x='{x1:.2f}' y='{y1:.2f}' width='{x2-x1:.2f}' height='{max(2.0, y2-y1):.2f}' "
            "fill='#fb7185' opacity='.28' stroke='#fb7185' stroke-width='1.0'/>"
        )
        parts.append(
            f"<text x='{x1+3:.2f}' y='{y1-3:.2f}' fill='#fb7185' class='tiny'>"
            f"B C{pair['left_label']}-C{pair['right_label']}</text>"
        )

    # Completed >=9seg complex-A split lines. Same geometry as standalone A audit.
    block_colors = {"up": "#22d3ee", "down": "#fb923c"}
    for unit in units:
        if unit.get("unit_type") != "upgrade_a_split_block":
            continue
        start_seg = segment_by_idx.get(int(unit["start_seg_idx"]))
        end_seg = segment_by_idx.get(int(unit["end_seg_idx"]))
        if start_seg is None or end_seg is None:
            continue
        x1, y1 = sx(int(unit["start_seg_idx"]) - 1), sy(float(start_seg["p1"]))
        x2, y2 = sx(int(unit["end_seg_idx"])), sy(float(end_seg["p2"]))
        color = block_colors.get(str(unit.get("direction")), "#e2e8f0")
        score = int(unit.get("strict_endpoint_extreme_score") or 0)
        stroke_width = 5.0 if score >= 1 else 3.6
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='{stroke_width}' stroke-dasharray='12 7' opacity='.96'/>"
        )
        parts.append(
            f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>"
            f"{unit['label']} {unit.get('direction')}({unit.get('segment_count')}) E{score}</text>"
        )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    payload = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"source={SOURCE_JSON}")
    print(f"html={HTML_OUT}")
    print(f"upgrade_a_split_units={payload.get('upgrade_a_split_unit_count', 0)}")
    print(f"skipped_same_upgrade_a_split_pairs={payload.get('skipped_same_upgrade_a_split_pair_count', 0)}")
    print(f"upgrade_b_pairs={payload.get('upgrade_b_pair_count', 0)}")
    print(f"upgrade_b_groups={payload.get('upgrade_b_group_count', 0)}")


if __name__ == "__main__":
    main()
