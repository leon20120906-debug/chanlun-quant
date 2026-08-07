from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import argparse
import json
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402
add_project_paths()
sys.path.insert(0, str(ENGINE))

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks  # noqa: E402

OUT = ROOT / "artifacts" / "l0_trend_visualization"
DEFAULT_INPUT = OUT / "l0_four_center_dedup_containment_midpoint_trends_500.json"
DEFAULT_JSON_OUT = OUT / "l0_same_level_walks_500.json"
DEFAULT_HTML_OUT = OUT / "l0_same_level_walks_500.html"


def _load_segments(path: Path, segments_key: str) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get(segments_key)
    if not isinstance(rows, list):
        raise SystemExit(f"input json missing list key: {segments_key}")
    return [dict(row) for row in rows]


def render(payload: dict) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    final_units = [dict(row) for row in payload.get("final_units") or []]
    red_splits = [dict(row) for row in payload.get("red_parent_splits") or []]
    segment_by_idx = {int(segment["idx"]): segment for segment in segments}
    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    for unit in final_units:
        ys.extend([float(unit.get("start_price", 0.0)), float(unit.get("end_price", 0.0))])
    width, height = max(2400, len(segments) * 18), 1080
    ml, mr, mt, mb = 58, 54, 58, 72
    xmin, xmax = min(xs) - 1, max(xs)
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.11 or 1.0
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + (float(value) - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - float(value)) / (ymax - ymin or 1) * (height - mt - mb)

    validation = payload.get("validation") or {}
    stage4 = payload.get("mixed_recomposition") or {}
    stage5 = payload.get("third_bsp_recomposition") or {}
    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0 same-level walks</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif;overflow:auto}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:11px;font-weight:800}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"L0 same-level walks v1：final={len(final_units)}；walk={len(payload.get('final_walks') or [])}；residual={len(payload.get('final_residuals') or [])}；boundary_pending={len(payload.get('final_boundary_pending_units') or [])}<br>"
            f"GG/DD冻结={len(red_splits)}；mixed={stage4.get('mixed_recomposition_count', 0)}；thirdBSP重组={stage5.get('third_bsp_recomposition_count', 0)}<br>"
            f"覆盖={validation.get('is_valid_full_cover')}；缺失={len(validation.get('missing_segment_indices') or [])}；重复={len(validation.get('duplicate_segment_indices') or [])}"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    # Raw L0 segments.
    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='1.45' opacity='.72'/>"
        )

    # Final units replace all temporary stage overlays.
    color_by_layer = {
        "ggdd_frozen_split": ("#22d3ee", "#fb923c", "12 7", 5.2),
        "mixed_recomposition": ("#fde047", "#fde047", "14 6", 5.0),
        "third_bsp_recomposition": ("#facc15", "#facc15", "18 5", 5.4),
        "stage1_original": ("#94a3b8", "#cbd5e1", "8 6", 3.0),
        "uncovered_edge_or_gap_residual": ("#a78bfa", "#a78bfa", "4 5", 3.0),
        "one_seg_residual_forward_rebalance": ("#22d3ee", "#fb7185", "10 4", 4.2),
        "one_seg_residual_backward_rebalance": ("#22d3ee", "#fb7185", "10 4", 4.2),
        "terminal_extreme_rebalance": ("#06b6d4", "#ef4444", "13 4", 5.0),
        "forward_endpoint_exception_recomposition": ("#a3e635", "#f472b6", "5 3", 5.5),
        "terminal_effective_endpoint_merge": ("#14b8a6", "#f97316", "16 5", 5.2),
    }
    for unit in final_units:
        start_idx, end_idx = int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        start_seg = segment_by_idx.get(start_idx)
        end_seg = segment_by_idx.get(end_idx)
        if start_seg is None or end_seg is None:
            continue
        direction = str(unit.get("direction") or "")
        up_color, down_color, dash, width_px = color_by_layer.get(str(unit.get("source_layer")), ("#e2e8f0", "#e2e8f0", "7 5", 3.0))
        color = up_color if direction == "up" else down_color
        if str(unit.get("unit_type")) in {"residual", "boundary_pending"}:
            color = "#a78bfa"
        x1 = sx(float(unit.get("effective_x1", start_idx - 1)))
        y1 = sy(float(unit.get("effective_p1", start_seg["p1"])))
        x2 = sx(float(unit.get("effective_x2", end_idx)))
        y2 = sy(float(unit.get("effective_p2", end_seg["p2"])))
        label = f"F{unit['final_unit_id']} {unit['label']} {direction}({unit['segment_count']}) {unit['source_layer']}"
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' opacity='.96'/>"
        )
        parts.append(f"<text x='{x1+3:.2f}' y='{y1-8:.2f}' fill='{color}' class='label'>{escape(label)}</text>")

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate unified L0 same-level walk split result.")
    parser.add_argument("--input-json", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--segments-key", default="segments")
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON_OUT)
    parser.add_argument("--html-out", type=Path, default=DEFAULT_HTML_OUT)
    args = parser.parse_args()

    segments = _load_segments(args.input_json, args.segments_key)
    payload = classify_l0_same_level_walks(segments)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    args.html_out.write_text(render(payload), encoding="utf-8")
    validation = payload.get("validation") or {}
    l1 = payload.get("l1_confirmation") or {}
    print(f"segments={payload['segment_count']}")
    print(f"final_units={validation.get('final_unit_count')} walks={validation.get('final_walk_count')} residuals={validation.get('final_residual_count')}")
    print(
        f"confirmed_l1={l1.get('confirmed_l1_count')} "
        f"candidate_l1={l1.get('candidate_l1_count')} "
        f"unconfirmed={l1.get('unconfirmed_final_unit_count')} "
        f"strict_pending={l1.get('strict_pending_l1_count')}"
    )
    print(f"full_cover={validation.get('is_valid_full_cover')}")
    print(f"json={args.json_out}")
    print(f"html={args.html_out}")


if __name__ == "__main__":
    main()
