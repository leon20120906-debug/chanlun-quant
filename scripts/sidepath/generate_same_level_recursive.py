from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Generate a visual L0→L4 recursive same-level decomposition report."""


import argparse
import json
import sys
from html import escape
from pathlib import Path


from _paths import REPO_ROOT as ROOT, add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_recursive  # noqa: E402


OUT = ROOT / "artifacts" / "l0_trend_visualization"
DEFAULT_INPUT = OUT / "l0_four_center_dedup_containment_midpoint_trends_500.json"
DEFAULT_JSON_OUT = OUT / "l0_to_l4_recursive_500.json"
DEFAULT_HTML_OUT = OUT / "l0_to_l4_recursive_500.html"


def _load_segments(path: Path, segments_key: str) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get(segments_key)
    if not isinstance(rows, list):
        raise SystemExit(f"input json missing list key: {segments_key}")
    return [dict(row) for row in rows]


def _render_level(entry: dict) -> str:
    payload = entry["payload"]
    segments = [dict(row) for row in payload.get("segments") or []]
    units = [dict(row) for row in payload.get("final_units") or []]
    if not segments:
        return ""
    width, height = max(1800, len(segments) * 18), 330
    ml, mr, mt, mb = 58, 42, 46, 48
    xs = [int(row["idx"]) for row in segments]
    ys = [float(row["p1"]) for row in segments] + [float(row["p2"]) for row in segments]
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.12 or 1.0
    ymin, ymax = ymin - pad, ymax + pad
    xmin, xmax = min(xs) - 1, max(xs)

    def sx(value: float) -> float:
        return ml + (float(value) - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - float(value)) / (ymax - ymin or 1) * (height - mt - mb)

    validation = entry["validation"]
    parts = [
        "<section class='level'>",
        (
            f"<h2>{escape(entry['level'])} → {escape(entry['next_level'])} "
            f"| 输入 {entry['input_segment_count']} seg | 确认输出 {entry['output_segment_count']} seg "
            f"| 边界待定 {validation['boundary_pending_count']}</h2>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]
    for segment in segments:
        color = "#34d399" if float(segment["p2"]) >= float(segment["p1"]) else "#ff4d6d"
        index = int(segment["idx"])
        parts.append(
            f"<line x1='{sx(index - 1):.2f}' y1='{sy(segment['p1']):.2f}' "
            f"x2='{sx(index):.2f}' y2='{sy(segment['p2']):.2f}' "
            f"stroke='{color}' stroke-width='1.25' opacity='.72'/>"
        )
    segment_by_idx = {int(row["idx"]): row for row in segments}
    for unit in units:
        start, end = int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        first, last = segment_by_idx.get(start), segment_by_idx.get(end)
        if first is None or last is None:
            continue
        direction = str(unit.get("direction") or "")
        if str(unit.get("unit_type") or "") != "walk":
            color, dash, width_px = "#a78bfa", "3 4", 3.2
        elif direction == "up":
            color, dash, width_px = "#22d3ee", "11 5", 4.2
        else:
            color, dash, width_px = "#fb923c", "11 5", 4.2
        parts.append(
            f"<line x1='{sx(start - 1):.2f}' y1='{sy(first['p1']):.2f}' "
            f"x2='{sx(end):.2f}' y2='{sy(last['p2']):.2f}' "
            f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' opacity='.95'/>"
        )
    parts.extend(["</svg>", "</section>"])
    return "".join(parts)


def render_combined(report: dict) -> str:
    """Render L0 atoms and all confirmed L1-L4 segments in one coordinate system."""
    levels = [dict(row) for row in report.get("levels") or []]
    if not levels:
        return "<!doctype html><html><body>no levels</body></html>"

    base_segments = [dict(row) for row in levels[0]["payload"].get("segments") or []]
    if not base_segments:
        return "<!doctype html><html><body>no segments</body></html>"

    width, height = max(2200, len(base_segments) * 20), 720
    ml, mr, mt, mb = 70, 55, 76, 62
    ys = [float(row["p1"]) for row in base_segments] + [float(row["p2"]) for row in base_segments]
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.10 or 1.0
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + float(value) / len(base_segments) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - float(value)) / (ymax - ymin or 1) * (height - mt - mb)

    level_style = {
        "L1": ("#22d3ee", 3.0, "10 5"),
        "L2": ("#f59e0b", 4.2, "14 6"),
        "L3": ("#e879f9", 5.4, "18 7"),
        "L4": ("#f8fafc", 7.0, "24 9"),
    }
    counts = {row["next_level"]: row["output_segment_count"] for row in levels}
    summary = " &rarr; ".join(
        [f"L0 {len(base_segments)}"] + [f"{name} {counts.get(name, 0)}" for name in level_style]
    )
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0-L4 combined recursion</title>",
        "<style>body{margin:0;background:#020617;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif;overflow:auto}",
        ".info{position:sticky;top:0;left:0;z-index:2;width:max-content;min-width:100vw;background:#020617ee;border-bottom:1px solid #475569;padding:10px 14px;font-weight:700}",
        ".legend{display:inline-flex;gap:16px;margin-left:22px}.legend span{white-space:nowrap}</style>",
        "</head><body>",
        f"<div class='info'>{escape(str(report.get('symbol') or ''))} 500 L0 seg | {summary}",
        "<span class='legend'><span style='color:#34d399'>L0 &#21407;&#23376;&#32447;&#27573;</span>",
        "<span style='color:#22d3ee'>L1</span><span style='color:#f59e0b'>L2</span>",
        "<span style='color:#e879f9'>L3</span><span style='color:#f8fafc'>L4</span>",
        "<span style='color:#94a3b8'>pending &#36793;&#30028;&#24453;&#23450;</span></span></div>",
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    for segment in base_segments:
        index = int(segment["idx"])
        color = "#34d399" if float(segment["p2"]) >= float(segment["p1"]) else "#ff4d6d"
        parts.append(
            f"<line x1='{sx(index - 1):.2f}' y1='{sy(segment['p1']):.2f}' "
            f"x2='{sx(index):.2f}' y2='{sy(segment['p2']):.2f}' "
            f"stroke='{color}' stroke-width='1.3' opacity='.72'/>"
        )

    for entry in levels:
        next_level = str(entry["next_level"])
        color, width_px, dash = level_style[next_level]
        for segment in entry.get("next_segments") or []:
            roots = [int(value) for value in segment.get("source_root_l0_segment_indices") or []]
            if not roots:
                continue
            start, end = min(roots), max(roots)
            parts.append(
                f"<line x1='{sx(start - 1):.2f}' y1='{sy(segment['p1']):.2f}' "
                f"x2='{sx(end):.2f}' y2='{sy(segment['p2']):.2f}' "
                f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' "
                f"stroke-linecap='round' opacity='.88'><title>{next_level}.{segment['idx']} "
                f"{segment.get('direction', '')} | L0 {start}-{end}</title></line>"
            )

    # Boundary-pending units are deliberately not projected as confirmed segments.
    # Draw them in gray on the target level so the chart explains why a higher-level
    # line stops before the right edge, without changing any recursive result.
    previous_next_segments: list[dict] = []
    for level_index, entry in enumerate(levels):
        if level_index == 0:
            local_roots = {int(row["idx"]): [int(row["idx"])] for row in base_segments}
        else:
            local_roots = {
                int(row["idx"]): [int(value) for value in row.get("source_root_l0_segment_indices") or []]
                for row in previous_next_segments
            }
        input_rows = {
            int(row["idx"]): row for row in entry["payload"].get("segments") or []
        }
        target_level = str(entry["next_level"])
        for unit in entry["payload"].get("final_units") or []:
            if str(unit.get("unit_type") or "") != "boundary_pending":
                continue
            local_indices = [int(value) for value in unit.get("segment_indices") or []]
            roots = [root for index in local_indices for root in local_roots.get(index, [])]
            if not roots or not local_indices:
                continue
            start, end = min(roots), max(roots)
            first = input_rows.get(min(local_indices))
            last = input_rows.get(max(local_indices))
            if first is None or last is None:
                continue
            x1, y1 = sx(start - 1), sy(first["p1"])
            x2, y2 = sx(end), sy(last["p2"])
            parts.append(
                f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
                "stroke='#94a3b8' stroke-width='4.5' stroke-dasharray='4 7' "
                f"stroke-linecap='round' opacity='.58'><title>{target_level} pending | "
                f"from {entry['level']} tail | L0 {start}-{end}</title></line>"
            )
            parts.append(
                f"<text x='{max(ml, x2 - 180):.2f}' y='{max(24, y2 - 10):.2f}' "
                "fill='#cbd5e1' font-size='13' font-weight='700' opacity='.86'>"
                f"{target_level} pending</text>"
            )
        previous_next_segments = [dict(row) for row in entry.get("next_segments") or []]

    parts.extend(["</svg>", "</body></html>"])
    return "".join(parts)

def main() -> None:
    parser = argparse.ArgumentParser(description="Generate recursive same-level L0 to L4 report.")
    parser.add_argument("--input-json", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--segments-key", default="segments")
    parser.add_argument("--symbol", default="")
    parser.add_argument("--max-level", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON_OUT)
    parser.add_argument("--html-out", type=Path, default=DEFAULT_HTML_OUT)
    args = parser.parse_args()
    report = classify_same_level_recursive(
        _load_segments(args.input_json, args.segments_key),
        symbol=args.symbol,
        max_level=args.max_level,
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    args.html_out.write_text(render_combined(report), encoding="utf-8")
    for row in report["levels"]:
        print(f"{row['level']} input={row['input_segment_count']} output={row['output_segment_count']}")
    print(f"json={args.json_out}")
    print(f"html={args.html_out}")


if __name__ == "__main__":
    main()
