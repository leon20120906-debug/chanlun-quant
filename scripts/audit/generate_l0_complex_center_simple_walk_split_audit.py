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
)


OUT = ROOT / "artifacts" / "l0_trend_visualization"
SOURCE_JSON = OUT / "l0_parent_internal_centers_500.json"
JSON_OUT = OUT / "l0_complex_center_simple_walk_split_audit_500.json"
HTML_OUT = OUT / "l0_complex_center_simple_walk_split_audit_500.html"


def render(payload: dict) -> str:
    segments = payload["segments"]
    centers = payload.get("source_centers") or []
    parents = payload.get("preliminary_trends") or []
    audits = payload["complex_center_audits"]
    audit_by_center_id = {int(row["center_id"]): row for row in audits}

    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    width, height = max(1900, len(segments) * 18), 980
    ml, mr, mt, mb = 60, 45, 42, 64
    xmin, xmax = min(xs) - 1, max(xs)
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.10 or 1
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + (value - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - value) / (ymax - ymin or 1) * (height - mt - mb)

    segment_by_idx = {int(segment["idx"]): segment for segment in segments}

    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0复杂中枢简单走势合法切分审计</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #475569;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:700}",
        ".small{font-size:10px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"复杂中枢: {payload['complex_center_count']}　"
            f"可完整切分: {payload['fully_splittable_complex_center_count']}　"
            f"未解: {payload['unresolved_complex_center_count']}　"
            f"吸收短残段: {payload.get('short_gap_absorbed_complex_center_count', 0)}个中枢/"
            f"{payload.get('absorbed_short_gap_segment_count', 0)}根seg<br>"
            f"端点严格极值: 双端{payload.get('best_solution_strict_endpoint_both_count', 0)} / "
            f"单端{payload.get('best_solution_strict_endpoint_one_count', 0)} / "
            f"无{payload.get('best_solution_strict_endpoint_none_count', 0)}"
            f"（总block {payload.get('best_solution_block_count', 0)}）　"
            "规则: 奇数段 + 首尾同向 + 内含3段中枢 + 相邻简单走势方向相反；只审计，不改父走势"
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
            f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' "
            f"stroke='{color}' stroke-width='2.6' stroke-dasharray='8 7' opacity='.55'/>"
        )
        parts.append(
            f"<text x='{x1+3}' y='{y1-7}' fill='{color}' class='label'>T{parent.get('normalized_trend_id')}</text>"
        )

    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1)}' y1='{sy(float(seg['p1']))}' "
            f"x2='{sx(idx)}' y2='{sy(float(seg['p2']))}' stroke='{color}' stroke-width='1.9'/>"
        )

    for center in centers:
        center_id = int(center["center_id"])
        x1, x2 = sx(int(center["start_seg_idx"]) - 1), sx(int(center["end_seg_idx"]))
        top, bottom = sy(float(center["zg"])), sy(float(center["zd"]))
        is_complex = center_id in audit_by_center_id
        color = "#fb7185" if is_complex else "#facc15"
        opacity = "44" if is_complex else "22"
        parts.append(
            f"<rect x='{x1}' y='{top}' width='{x2-x1}' height='{bottom-top}' "
            f"fill='{color}{opacity}' stroke='{color}' stroke-width='1.4'/>"
        )
        if is_complex:
            audit = audit_by_center_id[center_id]
            status = "OK" if audit["can_fully_split"] else "NO"
            absorbed = int(audit.get("absorbed_short_gap_segment_count") or 0)
            absorbed_label = f" +{absorbed}" if absorbed else ""
            parts.append(
                f"<text x='{x1+2}' y='{top-5}' fill='{color}' class='label'>"
                f"C{center_id}({center['segment_count']}) {status}{absorbed_label}</text>"
            )

    block_colors = {"up": "#22d3ee", "down": "#fb923c"}
    for audit in audits:
        if not audit.get("best_solutions"):
            x1 = sx(int(audit.get("split_domain_start_seg_idx", audit["source_start_seg_idx"])) - 1)
            x2 = sx(int(audit.get("split_domain_end_seg_idx", audit["source_end_seg_idx"])))
            y = mt + 24 + (int(audit["center_id"]) % 7) * 14
            parts.append(
                f"<line x1='{x1}' y1='{y}' x2='{x2}' y2='{y}' "
                "stroke='#ef4444' stroke-width='4' stroke-dasharray='2 5' opacity='.85'/>"
            )
            parts.append(
                f"<text x='{x1+3}' y='{y-4}' fill='#ef4444' class='small'>C{audit['center_id']} unresolved</text>"
            )
            continue
        solution = audit["best_solutions"][0]
        for block in solution["blocks"]:
            start_seg = segment_by_idx[int(block["start_seg_idx"])]
            end_seg = segment_by_idx[int(block["end_seg_idx"])]
            x1, y1 = sx(int(block["start_seg_idx"]) - 1), sy(float(start_seg["p1"]))
            x2, y2 = sx(int(block["end_seg_idx"])), sy(float(end_seg["p2"]))
            color = block_colors.get(str(block["direction"]), "#e2e8f0")
            stroke_width = 4.8 if int(block.get("endpoint_extreme_score") or 0) >= 1 else 3.4
            parts.append(
                f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' "
                f"stroke='{color}' stroke-width='{stroke_width}' stroke-dasharray='12 7' opacity='.9'/>"
            )
            parts.append(
                f"<text x='{x1+4}' y='{y1-9}' fill='{color}' class='label'>"
                f"C{audit['center_id']}.{block['solution_block_id']} {block['direction']}({block['segment_count']})"
                f" E{block.get('strict_endpoint_extreme_score', 0)}</text>"
            )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    payload = audit_l0_complex_center_simple_walk_splits(source)
    payload["source_centers"] = source.get("centers") or []
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"complex={payload['complex_center_count']}")
    print(f"fully_splittable={payload['fully_splittable_complex_center_count']}")
    print(f"unresolved={payload['unresolved_complex_center_count']}")
    print(f"short_gap_absorbed_centers={payload.get('short_gap_absorbed_complex_center_count', 0)}")
    print(f"absorbed_short_gap_segments={payload.get('absorbed_short_gap_segment_count', 0)}")
    print(
        "strict_endpoint_blocks="
        f"both:{payload.get('best_solution_strict_endpoint_both_count', 0)},"
        f"one:{payload.get('best_solution_strict_endpoint_one_count', 0)},"
        f"none:{payload.get('best_solution_strict_endpoint_none_count', 0)}"
    )
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
