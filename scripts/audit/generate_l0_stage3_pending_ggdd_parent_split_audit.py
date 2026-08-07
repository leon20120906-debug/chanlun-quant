from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import json
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402
add_project_paths()
sys.path.insert(0, str(ENGINE))

from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: E402
    audit_l0_complex_center_simple_walk_splits,
    build_l0_stage1_same_level_trends_after_upgrade_a,
    split_l0_stage1_pending_ggdd_parent_trends,
)

OUT = ROOT / "artifacts" / "l0_trend_visualization"
SOURCE_JSON = OUT / "l0_parent_internal_centers_500.json"
JSON_OUT = OUT / "l0_stage3_pending_ggdd_parent_split_audit_500.json"
HTML_OUT = OUT / "l0_stage3_pending_ggdd_parent_split_audit_500.html"


def build_payload() -> dict:
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    split_payload = audit_l0_complex_center_simple_walk_splits(source)
    stage1 = build_l0_stage1_same_level_trends_after_upgrade_a(source, split_payload)
    return split_l0_stage1_pending_ggdd_parent_trends(source, stage1)


def render(payload: dict) -> str:
    cases = [dict(row) for row in payload.get("red_parent_splits") or []]
    segments_by_idx = {int(row["idx"]): dict(row) for row in payload.get("segments") or []}
    pending_group_by_id = {
        int(row["pending_ggdd_overlap_group_id"]): dict(row)
        for row in payload.get("pending_ggdd_overlap_groups") or []
        if row.get("pending_ggdd_overlap_group_id") is not None
    }
    panel_w = 1700
    panel_h = 315
    width = panel_w
    height = max(360, 74 + panel_h * len(cases))
    ml, mr, mt, mb = 58, 38, 62, 44
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0 pending GG/DD red parent split audit</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:12px;font-weight:700}.tiny{font-size:10px}.title{font-size:14px;font-weight:800}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"红色 pending 父走势拆分审计：{payload.get('red_parent_trend_count', 0)}段；"
            f"可拆={payload.get('split_red_parent_trend_count', 0)}；"
            f"拆出子段={payload.get('split_block_count', 0)}<br>"
            "旁路审计：不修改原 Stage1；只把红色虚线父段按 3/5/7 同级别走势拆给你看"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    for case in cases:
        y0 = 74 + int(case["source_stage1_trend_id"]) * 0  # stable expression, no visual effect
        y0 = 74 + cases.index(case) * panel_h
        start = int(case["source_start_seg_idx"])
        end = int(case["source_end_seg_idx"])
        window_start = max(min(segments_by_idx), start - 2)
        window_end = min(max(segments_by_idx), end + 2)
        segs = [segments_by_idx[idx] for idx in range(window_start, window_end + 1) if idx in segments_by_idx]
        xs = [int(seg["idx"]) for seg in segs] or [0, 1]
        ys = [float(seg["p1"]) for seg in segs] + [float(seg["p2"]) for seg in segs]
        for block in case.get("split_blocks") or []:
            ys.extend([float(block["start_price"]), float(block["end_price"])])
        for gid in case.get("pending_ggdd_overlap_group_ids") or []:
            group = pending_group_by_id.get(int(gid), {})
            if group.get("dd") is not None and group.get("gg") is not None:
                ys.extend([float(group["dd"]), float(group["gg"])])
        xmin, xmax = min(xs) - 1, max(xs)
        ymin, ymax = min(ys), max(ys)
        pad = (ymax - ymin) * 0.18 or 1
        ymin, ymax = ymin - pad, ymax + pad

        def sx(v: float) -> float:
            return ml + (float(v) - xmin) / (xmax - xmin or 1) * (panel_w - ml - mr)

        def sy(v: float) -> float:
            return y0 + mt + (ymax - float(v)) / (ymax - ymin or 1) * (panel_h - mt - mb)

        parts.append(
            f"<rect x='12' y='{y0+10}' width='{panel_w-24}' height='{panel_h-22}' fill='#020617' "
            "opacity='.55' stroke='#334155' stroke-width='1' rx='8'/>"
        )
        title = (
            f"{case['source_stage1_label']} {case['source_stage1_type']} "
            f"{case['source_direction']}({case['source_segment_count']}) -> "
            f"{case['split_segment_counts']} {case['split_directions']}"
        )
        parts.append(f"<text x='24' y='{y0+34}' fill='#e2e8f0' class='title'>{escape(title)}</text>")

        # Pending GG/DD bands.
        for gid in case.get("pending_ggdd_overlap_group_ids") or []:
            group = pending_group_by_id.get(int(gid), {})
            if group.get("dd") is None or group.get("gg") is None:
                continue
            gx1 = sx(int(group.get("start_seg_idx", start)) - 1)
            gx2 = sx(int(group.get("end_seg_idx", end)))
            gy1 = sy(float(group["gg"]))
            gy2 = sy(float(group["dd"]))
            parts.append(
                f"<rect x='{gx1:.2f}' y='{gy1:.2f}' width='{gx2-gx1:.2f}' height='{max(3, gy2-gy1):.2f}' "
                "fill='#fb7185' opacity='.15' stroke='#fb7185' stroke-width='1.2' stroke-dasharray='5 5'/>"
            )
            parts.append(
                f"<text x='{gx1+4:.2f}' y='{gy1-5:.2f}' fill='#fb7185' class='tiny'>"
                f"GG/DD {escape(str(group.get('unit_labels', [])))}</text>"
            )

        # Original red parent trend, kept as background.
        start_seg = segments_by_idx[start]
        end_seg = segments_by_idx[end]
        parts.append(
            f"<line x1='{sx(start-1):.2f}' y1='{sy(float(start_seg['p1'])):.2f}' "
            f"x2='{sx(end):.2f}' y2='{sy(float(end_seg['p2'])):.2f}' "
            "stroke='#fb7185' stroke-width='5.2' stroke-dasharray='14 8' opacity='.35'/>"
        )
        parts.append(
            f"<text x='{sx(start-1)+4:.2f}' y='{sy(float(start_seg['p1']))-10:.2f}' "
            f"fill='#fb7185' class='label'>原红虚线 {escape(str(case['source_stage1_label']))}</text>"
        )

        # Raw L0 segments.
        for seg in segs:
            idx = int(seg["idx"])
            color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
            parts.append(
                f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
                f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
                f"stroke='{color}' stroke-width='1.6' opacity='.80'/>"
            )

        # Candidate split blocks.
        for block in case.get("split_blocks") or []:
            bstart = int(block["start_seg_idx"])
            bend = int(block["end_seg_idx"])
            bstart_seg = segments_by_idx[bstart]
            bend_seg = segments_by_idx[bend]
            direction = str(block.get("direction") or "")
            color = "#22d3ee" if direction == "up" else "#fb923c"
            parts.append(
                f"<line x1='{sx(bstart-1):.2f}' y1='{sy(float(bstart_seg['p1'])):.2f}' "
                f"x2='{sx(bend):.2f}' y2='{sy(float(bend_seg['p2'])):.2f}' "
                f"stroke='{color}' stroke-width='5.0' stroke-dasharray='12 7' opacity='.96'/>"
            )
            label = f"{block['label']} {direction}({block['segment_count']})"
            parts.append(
                f"<text x='{sx(bstart-1)+4:.2f}' y='{sy(float(bstart_seg['p1']))-9:.2f}' "
                f"fill='{color}' class='label'>{escape(label)}</text>"
            )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    payload = build_payload()
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"red_parent_trends={payload['red_parent_trend_count']}")
    print(f"split_red_parent_trends={payload['split_red_parent_trend_count']}")
    print(f"unresolved_red_parent_trends={payload['unresolved_red_parent_trend_count']}")
    print(f"split_blocks={payload['split_block_count']}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
