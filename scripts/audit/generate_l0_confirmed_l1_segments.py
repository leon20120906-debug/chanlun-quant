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
DEFAULT_JSON_OUT = OUT / "l0_confirmed_l1_segments_500.json"
DEFAULT_HTML_OUT = OUT / "l0_confirmed_l1_segments_500.html"


def _load_segments(path: Path, segments_key: str) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get(segments_key)
    if not isinstance(rows, list):
        raise SystemExit(f"input json missing list key: {segments_key}")
    return [dict(row) for row in rows]


def render(payload: dict) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    final_units = [dict(row) for row in payload.get("final_units") or []]
    l1_segments = [dict(row) for row in payload.get("confirmed_l1_segments") or []]
    l1_confirm = payload.get("l1_confirmation") or {}
    l1_validation = l1_confirm.get("validation") or {}
    shared_turn_anchors = [dict(row) for row in l1_confirm.get("shared_turn_anchors") or []]
    segment_by_idx = {int(segment["idx"]): segment for segment in segments}
    xs = [int(s["idx"]) for s in segments]
    ys = [float(s["p1"]) for s in segments] + [float(s["p2"]) for s in segments]
    for row in [*final_units, *l1_segments]:
        start_price = row.get("p1", row.get("start_price"))
        end_price = row.get("p2", row.get("end_price"))
        if start_price is not None:
            ys.append(float(start_price))
        if end_price is not None:
            ys.append(float(end_price))
        if row.get("effective_p1") is not None:
            ys.append(float(row["effective_p1"]))
        if row.get("effective_p2") is not None:
            ys.append(float(row["effective_p2"]))
        if row.get("high") is not None:
            ys.append(float(row["high"]))
        if row.get("low") is not None:
            ys.append(float(row["low"]))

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

    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0 confirmed L1 segments</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif;overflow:auto}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:12px;font-weight:900}.tiny{font-size:9px}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"Accepted L1 ranges from L0：confirmed={len(l1_segments)}；candidate={l1_confirm.get('candidate_l1_count', 0)}；"
            f"unconfirmed={l1_confirm.get('unconfirmed_final_unit_count', 0)}；strict_pending={l1_confirm.get('strict_pending_l1_count', 0)}<br>"
            f"L0 final_units={len(final_units)}；walk={len(payload.get('final_walks') or [])}；residual={len(payload.get('final_residuals') or [])}；boundary_pending={len(payload.get('final_boundary_pending_units') or [])}<br>"
            f"规则：L0 final_units 直接映射 L1，不做端点归一化/重组；"
            f"L1有效序列={l1_validation.get('is_valid_confirmed_l1_sequence')}；"
            f"重复={len(l1_validation.get('confirmed_duplicate_l0_segment_indices') or [])}；"
            f"未知={len(l1_validation.get('confirmed_unknown_l0_segment_indices') or [])}；"
            f"同向违规={len(l1_validation.get('confirmed_contiguous_direction_alternation_violations') or [])}"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='1.35' opacity='.65'/>"
        )

    for unit in final_units:
        start_idx, end_idx = int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        start_seg = segment_by_idx.get(start_idx)
        end_seg = segment_by_idx.get(end_idx)
        if start_seg is None or end_seg is None:
            continue
        direction = str(unit.get("direction") or "")
        color = "#38bdf8" if direction == "up" else "#fb923c"
        if str(unit.get("unit_type")) != "walk":
            color = "#a78bfa"
        parts.append(
            f"<line x1='{sx(start_idx-1):.2f}' y1='{sy(float(start_seg['p1'])):.2f}' "
            f"x2='{sx(end_idx):.2f}' y2='{sy(float(end_seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='2.2' stroke-dasharray='8 6' opacity='.22'/>"
        )

    for l1 in l1_segments:
        start_idx, end_idx = int(l1["begin_l0_seg_idx"]), int(l1["end_l0_seg_idx"])
        start_seg = segment_by_idx.get(start_idx)
        end_seg = segment_by_idx.get(end_idx)
        if start_seg is None or end_seg is None:
            continue
        direction = str(l1.get("direction") or "")
        color = "#22d3ee" if direction == "up" else "#f59e0b"
        # Real L0 boundaries are authoritative.  Older payloads may carry
        # effective visual endpoints; newer strict payloads intentionally omit
        # them, so a present-but-null field must still fall back to the real
        # segment endpoint.
        x1 = sx(float(l1.get("effective_x1") if l1.get("effective_x1") is not None else start_idx - 1))
        y1 = sy(float(l1.get("effective_p1") if l1.get("effective_p1") is not None else start_seg["p1"]))
        x2 = sx(float(l1.get("effective_x2") if l1.get("effective_x2") is not None else end_idx))
        y2 = sy(float(l1.get("effective_p2") if l1.get("effective_p2") is not None else end_seg["p2"]))
        source_ids = [int(value) for value in l1.get("source_final_unit_ids") or [l1.get("source_final_unit_id", -1)]]
        if len(source_ids) <= 3:
            source_id_text = "+".join(f"F{value}" for value in source_ids)
        else:
            source_id_text = f"F{source_ids[0]}..F{source_ids[-1]}"
        fallback = str(l1.get("l1_final_fallback_reason") or "none")
        fallback_mark = " FB" if fallback != "none" else ""
        label = (
            f"L1.{l1['idx']} {direction}({l1['segment_count']}) "
            f"{source_id_text} {l1['source_final_unit_label']}{fallback_mark}"
        )
        parts.append(
            f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
            f"stroke='{color}' stroke-width='5.8' opacity='.98'/>"
        )
        parts.append(f"<text x='{x1+3:.2f}' y='{y1-10:.2f}' fill='{color}' class='label'>{escape(label)}</text>")

    for anchor in shared_turn_anchors:
        if str(anchor.get("status") or "") != "confirmed":
            continue
        x = sx(float(anchor.get("anchor_x", 0.0)))
        y = sy(float(anchor.get("anchor_price", 0.0)))
        fill = "#facc15" if str(anchor.get("anchor_kind")) == "high" else "#c084fc"
        parts.append(
            f"<circle cx='{x:.2f}' cy='{y:.2f}' r='4.8' fill='{fill}' stroke='#0f172a' stroke-width='1.2' opacity='.95'/>"
        )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate confirmed L1 segments from stabilized L0 same-level walks.")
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
    l1 = payload.get("l1_confirmation") or {}
    validation = l1.get("validation") or {}
    print(f"segments={payload['segment_count']}")
    print(
        f"confirmed_l1={l1.get('confirmed_l1_count')} "
        f"candidate_l1={l1.get('candidate_l1_count')} "
        f"unconfirmed={l1.get('unconfirmed_final_unit_count')} "
        f"strict_pending={l1.get('strict_pending_l1_count')}"
    )
    print(f"valid_confirmed_l1_sequence={validation.get('is_valid_confirmed_l1_sequence')}")
    print(f"json={args.json_out}")
    print(f"html={args.html_out}")


if __name__ == "__main__":
    main()
