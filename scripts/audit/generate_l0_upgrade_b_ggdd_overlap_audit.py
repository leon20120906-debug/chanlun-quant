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
    classify_l0_post_upgrade_a_split_ggdd_overlaps,
)


OUT = ROOT / "artifacts" / "l0_trend_visualization"
SOURCE_JSON = OUT / "l0_parent_internal_centers_500.json"
JSON_OUT = OUT / "l0_upgrade_b_ggdd_overlap_audit_500.json"
HTML_OUT = OUT / "l0_upgrade_b_ggdd_overlap_audit_500.html"


def _fmt(value: object, digits: int = 5) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def render(payload: dict) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    units = [dict(row) for row in payload.get("post_a_units") or []]
    pairs = [dict(row) for row in payload.get("upgrade_b_pairs") or []]
    groups = [dict(row) for row in payload.get("upgrade_b_groups") or []]
    parents = [dict(row) for row in payload.get("preliminary_trends") or []]
    unit_by_id = {int(row["unit_id"]): row for row in units}
    b_unit_ids = {int(unit_id) for group in groups for unit_id in group.get("unit_ids") or []}
    segment_by_idx = {int(segment["idx"]): segment for segment in segments}

    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    for unit in units:
        ys.extend([float(unit["dd"]), float(unit["gg"]), float(unit.get("zd", unit["dd"])), float(unit.get("zg", unit["gg"]))])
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
        "<title>L0 post-upgrade-A GG/DD overlap audit</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:700}.small{font-size:10px}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"复杂B审计：post-A units={payload.get('post_a_unit_count', 0)}，"
            f"A拆分块={payload.get('upgrade_a_split_unit_count', 0)}，"
            f"原中枢={payload.get('original_center_unit_count', 0)}，"
            f"跳过同A内部={payload.get('skipped_same_upgrade_a_split_pair_count', 0)}，"
            f"pairs={payload.get('upgrade_b_pair_count', 0)}，groups={payload.get('upgrade_b_group_count', 0)}<br>"
            "顺序口径：先用已完成的 ≥9seg 复杂A拆分替换原中枢；同一个A拆分内部不再检查B重叠，只检查跨单元/跨来源相邻关系；不重扫L0，不改父走势"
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
            f"stroke='{color}' stroke-width='2.4' stroke-dasharray='8 7' opacity='.38'/>"
        )
        parts.append(
            f"<text x='{x1+3:.2f}' y='{y1-7:.2f}' fill='{color}' class='label'>T{parent.get('normalized_trend_id')}</text>"
        )

    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' stroke='{color}' stroke-width='1.8'/>"
        )

    # Keep the completed >=9seg complex-A split visually identical to the
    # standalone simple-walk audit: dashed line from start endpoint to end
    # endpoint, same up/down colors and E-score labels.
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
        stroke_width = 4.8 if score >= 1 else 3.4
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='{stroke_width}' stroke-dasharray='12 7' opacity='.92'/>"
        )
        parts.append(
            f"<text x='{x1+4:.2f}' y='{y1-9:.2f}' fill='{color}' class='label'>"
            f"{unit['label']} {unit.get('direction')}({unit.get('segment_count')}) E{score}</text>"
        )

    # Pair overlap bands are drawn under unit outlines.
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
            "fill='#fb7185' opacity='.20' stroke='#fb7185' stroke-width='.9'/>"
        )

    for unit in units:
        unit_id = int(unit["unit_id"])
        x1, x2 = sx(int(unit["start_seg_idx"]) - 1), sx(int(unit["end_seg_idx"]))
        top, bottom = sy(float(unit["gg"])), sy(float(unit["dd"]))
        is_split = unit.get("unit_type") == "upgrade_a_split_block"
        in_b = unit_id in b_unit_ids
        color = "#a855f7" if is_split else "#38bdf8"
        if in_b:
            color = "#f472b6"
        fill_opacity = ".17" if is_split else ".11"
        parts.append(
            f"<rect x='{x1:.2f}' y='{top:.2f}' width='{x2-x1:.2f}' height='{bottom-top:.2f}' "
            f"fill='{color}' opacity='{fill_opacity}' stroke='{color}' stroke-width='1.4' stroke-dasharray='5 4'/>"
        )
        zd = unit.get("zd")
        zg = unit.get("zg")
        if zd is not None and zg is not None:
            core_top, core_bottom = sy(float(zg)), sy(float(zd))
            parts.append(
                f"<rect x='{x1:.2f}' y='{core_top:.2f}' width='{x2-x1:.2f}' height='{max(2.0, core_bottom-core_top):.2f}' "
                "fill='#facc15' opacity='.16' stroke='#facc15' stroke-width='.8'/>"
            )
        label = str(unit.get("label", unit_id))
        suffix = "A" if is_split else "C"
        parts.append(
            f"<text x='{x1+2:.2f}' y='{top-5:.2f}' fill='{color}' class='label'>"
            f"{label} {suffix} DD/GG {_fmt(unit['dd'])}-{_fmt(unit['gg'])}</text>"
        )

    for group in groups:
        rows = [unit_by_id[int(uid)] for uid in group.get("unit_ids") or [] if int(uid) in unit_by_id]
        if not rows:
            continue
        x1, x2 = sx(int(rows[0]["start_seg_idx"]) - 1), sx(int(rows[-1]["end_seg_idx"]))
        y1, y2 = sy(float(group["gg"])), sy(float(group["dd"]))
        parts.append(
            f"<rect x='{x1:.2f}' y='{y1:.2f}' width='{x2-x1:.2f}' height='{y2-y1:.2f}' "
            "fill='none' stroke='#f472b6' stroke-width='2.8' stroke-dasharray='12 8' opacity='.98'/>"
        )
        parts.append(
            f"<text x='{x1+4:.2f}' y='{y1-13:.2f}' fill='#f472b6' class='label'>"
            f"B{group['upgrade_b_group_id']} P{group['parent_trend_id']} {group['unit_labels']}</text>"
        )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    split_payload = audit_l0_complex_center_simple_walk_splits(source)
    payload = classify_l0_post_upgrade_a_split_ggdd_overlaps(source, split_payload)
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"post_a_units={payload['post_a_unit_count']}")
    print(f"upgrade_a_split_units={payload['upgrade_a_split_unit_count']}")
    print(f"original_center_units={payload['original_center_unit_count']}")
    print(f"skipped_same_upgrade_a_split_pairs={payload.get('skipped_same_upgrade_a_split_pair_count', 0)}")
    print(f"upgrade_b_pairs={payload['upgrade_b_pair_count']}")
    print(f"upgrade_b_groups={payload['upgrade_b_group_count']}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
