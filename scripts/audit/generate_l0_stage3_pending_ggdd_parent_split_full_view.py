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
JSON_OUT = OUT / "l0_stage3_pending_ggdd_parent_split_full_view_500.json"
HTML_OUT = OUT / "l0_stage3_pending_ggdd_parent_split_full_view_500.html"


def build_payload() -> dict:
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    split_payload = audit_l0_complex_center_simple_walk_splits(source)
    stage1 = build_l0_stage1_same_level_trends_after_upgrade_a(source, split_payload)
    stage3 = split_l0_stage1_pending_ggdd_parent_trends(source, stage1)
    return {
        **stage3,
        "preliminary_trends": stage1.get("preliminary_trends") or source.get("preliminary_trends") or [],
        "view": "full_timeline_overlay",
    }


def render(payload: dict) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    parents = [dict(row) for row in payload.get("preliminary_trends") or []]
    trends = [dict(row) for row in payload.get("stage1_trends") or []]
    pending_groups = [dict(row) for row in payload.get("pending_ggdd_overlap_groups") or []]
    red_splits = [dict(row) for row in payload.get("red_parent_splits") or []]
    segment_by_idx = {int(segment["idx"]): segment for segment in segments}
    split_by_stage1_id = {int(row["source_stage1_trend_id"]): row for row in red_splits}
    pending_by_trend_id: dict[int, list[dict]] = {}
    for group in pending_groups:
        pending_by_trend_id.setdefault(int(group["stage1_trend_id"]), []).append(group)

    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    for trend in trends:
        ys.extend([float(trend["start_price"]), float(trend["end_price"])])
    for split in red_splits:
        for block in split.get("split_blocks") or []:
            ys.extend([float(block["start_price"]), float(block["end_price"])])
    for group in pending_groups:
        if group.get("dd") is not None and group.get("gg") is not None:
            ys.extend([float(group["dd"]), float(group["gg"])])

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
        "<title>L0 stage3 pending GG/DD parent split full view</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:700}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"Stage3 全局图：原 Stage1={payload.get('stage1_trend_count', 0)}段；"
            f"红色pending父走势={payload.get('red_parent_trend_count', 0)}；"
            f"已拆={payload.get('split_red_parent_trend_count', 0)}；"
            f"拆出子段={payload.get('split_block_count', 0)}<br>"
            "GG/DD 已拆父段只显示新 G 子段；不再叠画旧父段线；不修改原 Stage1 数据"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    # Frozen original parent trends as faint context.
    for parent in parents:
        if parent.get("start_point_pos") is None or parent.get("end_point_pos") is None:
            continue
        x1, x2 = sx(float(parent["start_point_pos"])), sx(float(parent["end_point_pos"]))
        y1, y2 = sy(float(parent["start_price"])), sy(float(parent["end_price"]))
        color = "#22d3ee" if parent.get("direction") == "up" else "#64748b"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='1.8' stroke-dasharray='8 7' opacity='.18'/>"
        )

    # Raw L0 segments.
    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='1.5' opacity='.75'/>"
        )

    # Pending GG/DD ranges.
    for group in pending_groups:
        trend = next((row for row in trends if int(row["stage1_trend_id"]) == int(group["stage1_trend_id"])), None)
        if trend is None or group.get("dd") is None or group.get("gg") is None:
            continue
        x1 = sx(int(trend["start_seg_idx"]) - 1)
        x2 = sx(int(trend["end_seg_idx"]))
        y1, y2 = sy(float(group["gg"])), sy(float(group["dd"]))
        parts.append(
            f"<rect x='{x1:.2f}' y='{y1:.2f}' width='{x2-x1:.2f}' height='{max(3.0, y2-y1):.2f}' "
            "fill='#fb7185' opacity='.11' stroke='#fb7185' stroke-width='1.1' stroke-dasharray='5 5'/>"
        )

    # Stage1 original trend lines. Red parents to be split are kept faint.
    for trend in trends:
        start_seg = segment_by_idx.get(int(trend["start_seg_idx"]))
        end_seg = segment_by_idx.get(int(trend["end_seg_idx"]))
        if start_seg is None or end_seg is None:
            continue
        x1, y1 = sx(int(trend["start_seg_idx"]) - 1), sy(float(start_seg["p1"]))
        x2, y2 = sx(int(trend["end_seg_idx"])), sy(float(end_seg["p2"]))
        source_type = str(trend["source_type"])
        direction = str(trend.get("direction") or "")
        pending = bool(pending_by_trend_id.get(int(trend["stage1_trend_id"])))
        will_split = int(trend["stage1_trend_id"]) in split_by_stage1_id
        if will_split:
            # 展示层必须避免“看起来还是原来的分段”：GG/DD 已拆父段
            # 不再叠画旧 Stage1 父段线，只在后面的 Stage3 层画新 G 子段。
            # 数据层仍保留原 Stage1，保证不改已落地规则。
            continue
        if source_type == "upgrade_a_split":
            color = "#22d3ee" if direction == "up" else "#fb923c"
            dash = "12 7"
            width_px = 4.8 if int(trend.get("strict_endpoint_extreme_score") or 0) >= 1 else 3.6
            opacity = .90
            label = f"{trend['label']} {direction}({trend['segment_count']})"
        elif source_type == "third_bsp_refined":
            color = "#fb7185" if pending else ("#22d3ee" if direction == "up" else "#fb923c")
            dash = "6 4"
            width_px = 4.0 if not pending else 4.2
            opacity = .90
            label = f"{trend['label']} {direction}({trend['segment_count']}) 3BSP"
        else:
            color = "#fb7185" if pending else ("#94a3b8" if source_type == "parent_residual" else "#e2e8f0")
            dash = "10 6" if source_type == "parent_residual" else "7 5"
            width_px = 4.2 if pending else 3.0
            opacity = .90
            label = f"{trend['label']} {source_type}({trend['segment_count']})"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' opacity='{opacity}'/>"
        )
        if not will_split:
            parts.append(
                f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>{escape(label)}</text>"
            )

    # Stage3 proposed splits for red parent trends.
    for split in red_splits:
        for block in split.get("split_blocks") or []:
            start_idx, end_idx = int(block["start_seg_idx"]), int(block["end_seg_idx"])
            start_seg = segment_by_idx.get(start_idx)
            end_seg = segment_by_idx.get(end_idx)
            if start_seg is None or end_seg is None:
                continue
            direction = str(block.get("direction") or "")
            color = "#22d3ee" if direction == "up" else "#fb923c"
            x1, y1 = sx(start_idx - 1), sy(float(start_seg["p1"]))
            x2, y2 = sx(end_idx), sy(float(end_seg["p2"]))
            label = f"{block['label']} {direction}({block['segment_count']})"
            parts.append(
                f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
                f"stroke='{color}' stroke-width='5.2' stroke-dasharray='12 7' opacity='.98'/>"
            )
            parts.append(
                f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>{escape(label)}</text>"
            )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    payload = build_payload()
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"red_parent_trends={payload['red_parent_trend_count']}")
    print(f"split_red_parent_trends={payload['split_red_parent_trend_count']}")
    print(f"split_blocks={payload['split_block_count']}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
