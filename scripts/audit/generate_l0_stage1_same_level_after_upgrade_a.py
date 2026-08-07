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
    audit_l0_complex_center_simple_walk_splits,
    build_l0_stage1_same_level_trends_after_upgrade_a,
)


OUT = ROOT / "artifacts" / "l0_trend_visualization"
SOURCE_JSON = OUT / "l0_parent_internal_centers_500.json"
JSON_OUT = OUT / "l0_stage1_same_level_after_upgrade_a_500.json"
HTML_OUT = OUT / "l0_stage1_same_level_after_upgrade_a_500.html"


def render(payload: dict) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    parents = [dict(row) for row in payload.get("preliminary_trends") or []]
    trends = [dict(row) for row in payload.get("stage1_trends") or []]
    pending_groups = [dict(row) for row in payload.get("pending_ggdd_overlap_groups") or []]
    segment_by_idx = {int(segment["idx"]): segment for segment in segments}
    pending_by_trend_id = {
        int(group["stage1_trend_id"]): group
        for group in pending_groups
    }

    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    for trend in trends:
        ys.extend([float(trend["start_price"]), float(trend["end_price"])])
    for group in pending_groups:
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
        "<title>L0 stage1 same-level trends after upgrade-A split</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:700}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"第一阶段同级别走势：{payload.get('stage1_trend_count', 0)}段；"
            f"A拆分段={payload.get('upgrade_a_split_trend_count', 0)}，"
            f"父段残留={payload.get('parent_residual_trend_count', 0)}，"
            f"未变父段={payload.get('unchanged_parent_trend_count', 0)}，"
            f"三买卖精细段={payload.get('third_bsp_refined_trend_count', 0)}，"
            f"待处理GG/DD重叠父段={payload.get('pending_ggdd_overlap_stage1_trend_count', 0)}<br>"
            "规则：落地 ≥9seg 复杂A拆分；普通父段/残留段若内部出现反向三买三卖，则局部拆成 3/5/7 同级别走势；GG/DD 重叠仍只标 pending"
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
            f"stroke='{color}' stroke-width='1.8' stroke-dasharray='8 7' opacity='.20'/>"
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

    # Pending residual intervals: mark the parent segment, not individual B pairs.
    for group in pending_groups:
        trend = next((row for row in trends if int(row["stage1_trend_id"]) == int(group["stage1_trend_id"])), None)
        if trend is None:
            continue
        x1 = sx(int(trend["start_seg_idx"]) - 1)
        x2 = sx(int(trend["end_seg_idx"]))
        y1, y2 = sy(float(group["gg"])), sy(float(group["dd"]))
        parts.append(
            f"<rect x='{x1:.2f}' y='{y1:.2f}' width='{x2-x1:.2f}' height='{max(3.0, y2-y1):.2f}' "
            "fill='#fb7185' opacity='.16' stroke='#fb7185' stroke-width='1.2' stroke-dasharray='5 5'/>"
        )
        parts.append(
            f"<text x='{x1+4:.2f}' y='{y1-5:.2f}' fill='#fb7185' class='label'>"
            f"pending GG/DD {group['unit_labels']}</text>"
        )

    # Stage1 same-level trend lines.
    for trend in trends:
        start_seg = segment_by_idx.get(int(trend["start_seg_idx"]))
        end_seg = segment_by_idx.get(int(trend["end_seg_idx"]))
        if start_seg is None or end_seg is None:
            continue
        x1, y1 = sx(int(trend["start_seg_idx"]) - 1), sy(float(start_seg["p1"]))
        x2, y2 = sx(int(trend["end_seg_idx"])), sy(float(end_seg["p2"]))
        source_type = str(trend["source_type"])
        direction = str(trend.get("direction") or "")
        pending = int(trend["stage1_trend_id"]) in pending_by_trend_id
        if source_type == "upgrade_a_split":
            color = "#22d3ee" if direction == "up" else "#fb923c"
            dash = "12 7"
            width_px = 4.8 if int(trend.get("strict_endpoint_extreme_score") or 0) >= 1 else 3.6
            label = f"{trend['label']} {direction}({trend['segment_count']})"
        elif source_type == "third_bsp_refined":
            color = "#22d3ee" if direction == "up" else "#fb923c"
            dash = "6 4"
            width_px = 4.0
            label = f"{trend['label']} {direction}({trend['segment_count']}) 3BSP"
        else:
            color = "#fb7185" if pending else ("#94a3b8" if source_type == "parent_residual" else "#e2e8f0")
            dash = "10 6" if source_type == "parent_residual" else "7 5"
            width_px = 4.2 if pending else 3.0
            label = f"{trend['label']} {source_type}({trend['segment_count']})"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' opacity='.95'/>"
        )
        parts.append(
            f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>{label}</text>"
        )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    split_payload = audit_l0_complex_center_simple_walk_splits(source)
    payload = build_l0_stage1_same_level_trends_after_upgrade_a(source, split_payload)
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"stage1_trends={payload['stage1_trend_count']}")
    print(f"upgrade_a_split_trends={payload['upgrade_a_split_trend_count']}")
    print(f"parent_residual_trends={payload['parent_residual_trend_count']}")
    print(f"unchanged_parent_trends={payload['unchanged_parent_trend_count']}")
    print(f"third_bsp_refined_trends={payload.get('third_bsp_refined_trend_count', 0)}")
    print(f"third_bsp_refinement_events={payload.get('third_bsp_refinement_event_count', 0)}")
    print(f"pending_ggdd_overlap_stage1_trends={payload['pending_ggdd_overlap_stage1_trend_count']}")
    print(f"rebalance_boundaries={payload.get('rebalance_boundary_count', 0)}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
