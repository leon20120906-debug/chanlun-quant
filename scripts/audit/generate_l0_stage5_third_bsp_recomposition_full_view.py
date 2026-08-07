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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from generate_l0_stage3_pending_ggdd_parent_split_full_view import build_payload as build_stage3_payload  # noqa: E402
from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: E402
    audit_l0_stage3_mixed_fragment_recomposition,
    audit_l0_stage4_non_frozen_third_bsp_recomposition,
)

OUT = ROOT / "artifacts" / "l0_trend_visualization"
JSON_OUT = OUT / "l0_stage5_third_bsp_recomposition_full_view_500.json"
HTML_OUT = OUT / "l0_stage5_third_bsp_recomposition_full_view_500.html"


def build_payload() -> dict:
    stage3 = build_stage3_payload()
    mixed = audit_l0_stage3_mixed_fragment_recomposition(stage3)
    stage4 = {
        **stage3,
        "mixed_recomposition": {
            key: value for key, value in mixed.items() if key != "stage3_payload"
        },
        "view": "stage4_mixed_recomposition_overlay",
    }
    third = audit_l0_stage4_non_frozen_third_bsp_recomposition(stage4)
    return {
        **stage4,
        "third_bsp_recomposition": {
            key: value for key, value in third.items() if key != "stage4_payload"
        },
        "view": "stage5_third_bsp_recomposition_overlay",
    }


def render(payload: dict) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    parents = [dict(row) for row in payload.get("preliminary_trends") or []]
    trends = [dict(row) for row in payload.get("stage1_trends") or []]
    pending_groups = [dict(row) for row in payload.get("pending_ggdd_overlap_groups") or []]
    red_splits = [dict(row) for row in payload.get("red_parent_splits") or []]
    mixed_rows = [dict(row) for row in (payload.get("mixed_recomposition") or {}).get("mixed_recompositions") or []]
    third_rows = [dict(row) for row in (payload.get("third_bsp_recomposition") or {}).get("third_bsp_recompositions") or []]

    segment_by_idx = {int(segment["idx"]): segment for segment in segments}
    split_by_stage1_id = {int(row["source_stage1_trend_id"]): row for row in red_splits}
    mixed_stage1_ids = {
        int(stage1_id)
        for row in mixed_rows
        for stage1_id in row.get("source_stage1_trend_ids") or []
    }
    third_stage1_ids = {
        int(stage1_id)
        for row in third_rows
        for stage1_id in row.get("source_stage1_trend_ids") or []
    }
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
    for row in mixed_rows:
        for block in row.get("split_blocks") or []:
            ys.extend([float(block["start_price"]), float(block["end_price"])])
    for row in third_rows:
        for block in row.get("split_blocks") or []:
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
        "<title>L0 stage5 third-BSP recomposition full view</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:700}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"Stage4 混合局部重组图：Stage1={payload.get('stage1_trend_count', 0)}段；"
            f"GG/DD已拆={payload.get('split_red_parent_trend_count', 0)}；"
            f"混合重组={len(mixed_rows)}组 / "
            f"{(payload.get('mixed_recomposition') or {}).get('mixed_recomposed_block_count', 0)}段<br>"
            "保护规则：不重算已落地 GG/DD G 段；混合重组只隐藏对应旧碎片线，数据仍保留"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    for parent in parents:
        if parent.get("start_point_pos") is None or parent.get("end_point_pos") is None:
            continue
        x1, x2 = sx(float(parent["start_point_pos"])), sx(float(parent["end_point_pos"]))
        y1, y2 = sy(float(parent["start_price"])), sy(float(parent["end_price"]))
        color = "#22d3ee" if parent.get("direction") == "up" else "#64748b"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='1.8' stroke-dasharray='8 7' opacity='.16'/>"
        )

    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='1.5' opacity='.75'/>"
        )

    for group in pending_groups:
        trend = next((row for row in trends if int(row["stage1_trend_id"]) == int(group["stage1_trend_id"])), None)
        if trend is None or group.get("dd") is None or group.get("gg") is None:
            continue
        x1 = sx(int(trend["start_seg_idx"]) - 1)
        x2 = sx(int(trend["end_seg_idx"]))
        y1, y2 = sy(float(group["gg"])), sy(float(group["dd"]))
        parts.append(
            f"<rect x='{x1:.2f}' y='{y1:.2f}' width='{x2-x1:.2f}' height='{max(3.0, y2-y1):.2f}' "
            "fill='#fb7185' opacity='.10' stroke='#fb7185' stroke-width='1.1' stroke-dasharray='5 5'/>"
        )

    for trend in trends:
        stage1_id = int(trend["stage1_trend_id"])
        if stage1_id in split_by_stage1_id or stage1_id in mixed_stage1_ids or stage1_id in third_stage1_ids:
            continue
        start_seg = segment_by_idx.get(int(trend["start_seg_idx"]))
        end_seg = segment_by_idx.get(int(trend["end_seg_idx"]))
        if start_seg is None or end_seg is None:
            continue
        x1, y1 = sx(int(trend["start_seg_idx"]) - 1), sy(float(start_seg["p1"]))
        x2, y2 = sx(int(trend["end_seg_idx"])), sy(float(end_seg["p2"]))
        source_type = str(trend["source_type"])
        direction = str(trend.get("direction") or "")
        pending = bool(pending_by_trend_id.get(stage1_id))
        if source_type == "upgrade_a_split":
            color = "#22d3ee" if direction == "up" else "#fb923c"
            dash, width_px = "12 7", 4.8
            label = f"{trend['label']} {direction}({trend['segment_count']})"
        elif source_type == "third_bsp_refined":
            color = "#fb7185" if pending else ("#22d3ee" if direction == "up" else "#fb923c")
            dash, width_px = "6 4", 4.0
            label = f"{trend['label']} {direction}({trend['segment_count']}) 3BSP"
        else:
            color = "#fb7185" if pending else ("#94a3b8" if source_type == "parent_residual" else "#e2e8f0")
            dash = "10 6" if source_type == "parent_residual" else "7 5"
            width_px = 4.2 if pending else 3.0
            label = f"{trend['label']} {source_type}({trend['segment_count']})"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' opacity='.88'/>"
        )
        parts.append(f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>{escape(label)}</text>")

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
            parts.append(f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>{escape(label)}</text>")

    for row in mixed_rows:
        for block in row.get("split_blocks") or []:
            start_idx, end_idx = int(block["start_seg_idx"]), int(block["end_seg_idx"])
            start_seg = segment_by_idx.get(start_idx)
            end_seg = segment_by_idx.get(end_idx)
            if start_seg is None or end_seg is None:
                continue
            direction = str(block.get("direction") or "")
            color = "#fde047"
            x1, y1 = sx(start_idx - 1), sy(float(start_seg["p1"]))
            x2, y2 = sx(end_idx), sy(float(end_seg["p2"]))
            label = f"{block['label']} {direction}({block['segment_count']})"
            parts.append(
                f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
                "stroke='#fde047' stroke-width='5.0' stroke-dasharray='14 6' opacity='.98'/>"
            )
            parts.append(f"<text x='{x1+4:.2f}' y='{y1-10:.2f}' fill='{color}' class='label'>{escape(label)}</text>")

    for row in third_rows:
        for block in row.get("split_blocks") or []:
            start_idx, end_idx = int(block["start_seg_idx"]), int(block["end_seg_idx"])
            start_seg = segment_by_idx.get(start_idx)
            end_seg = segment_by_idx.get(end_idx)
            if start_seg is None or end_seg is None:
                continue
            direction = str(block.get("direction") or "")
            color = "#facc15"
            x1, y1 = sx(start_idx - 1), sy(float(start_seg["p1"]))
            x2, y2 = sx(end_idx), sy(float(end_seg["p2"]))
            label = f"{block['label']} {direction}({block['segment_count']}) 3BSP-R"
            parts.append(
                f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
                "stroke='#facc15' stroke-width='5.4' stroke-dasharray='18 5' opacity='.98'/>"
            )
            parts.append(f"<text x='{x1+4:.2f}' y='{y1-12:.2f}' fill='{color}' class='label'>{escape(label)}</text>")

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    payload = build_payload()
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    mixed = payload.get("mixed_recomposition") or {}
    third = payload.get("third_bsp_recomposition") or {}
    print(f"red_parent_trends={payload['red_parent_trend_count']}")
    print(f"split_red_parent_trends={payload['split_red_parent_trend_count']}")
    print(f"mixed_recompositions={mixed.get('mixed_recomposition_count', 0)}")
    print(f"mixed_blocks={mixed.get('mixed_recomposed_block_count', 0)}")
    print(f"third_bsp_recompositions={third.get('third_bsp_recomposition_count', 0)}")
    print(f"third_bsp_blocks={third.get('third_bsp_recomposed_block_count', 0)}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
