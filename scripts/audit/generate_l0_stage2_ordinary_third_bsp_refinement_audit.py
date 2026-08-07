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
from html import escape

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
JSON_OUT = OUT / "l0_stage2_ordinary_third_bsp_refinement_audit_500.json"
HTML_OUT = OUT / "l0_stage2_ordinary_third_bsp_refinement_audit_500.html"


def _seg_low(segment: dict) -> float:
    return float(segment.get("low", min(float(segment["p1"]), float(segment["p2"]))))


def _seg_high(segment: dict) -> float:
    return float(segment.get("high", max(float(segment["p1"]), float(segment["p2"]))))


def build_payload() -> dict:
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    split_payload = audit_l0_complex_center_simple_walk_splits(source)
    stage1 = build_l0_stage1_same_level_trends_after_upgrade_a(source, split_payload)

    segments_by_idx = {int(row["idx"]): dict(row) for row in stage1.get("segments") or []}
    centers_by_id = {int(row["center_id"]): dict(row) for row in source.get("centers") or []}
    trends = [dict(row) for row in stage1.get("stage1_trends") or []]
    cases: list[dict] = []
    for event in stage1.get("third_bsp_refinement_events") or []:
        event_id = int(event["third_bsp_refinement_event_id"])
        source_start = int(event["source_stage1_start_seg_idx"])
        source_end = int(event["source_stage1_end_seg_idx"])
        window_start = max(min(segments_by_idx), source_start - 3)
        window_end = min(max(segments_by_idx), source_end + 3)
        refined = [
            dict(row)
            for row in trends
            if int(row.get("third_bsp_refinement_event_id", -1)) == event_id
        ]
        center = centers_by_id.get(int(event["center_id"]), {})
        cases.append(
            {
                "case_id": len(cases),
                "third_bsp_refinement_event": dict(event),
                "source_stage1_label": str(event["source_stage1_label"]),
                "source_start_seg_idx": source_start,
                "source_end_seg_idx": source_end,
                "window_start_seg_idx": window_start,
                "window_end_seg_idx": window_end,
                "center": center,
                "refined_trends": refined,
                "segments": [
                    segments_by_idx[idx]
                    for idx in range(window_start, window_end + 1)
                    if idx in segments_by_idx
                ],
                "rule": "ordinary_parent_or_residual_with_internal_contradictory_third_bsp_is_locally_split_into_3_5_7_walks",
            }
        )

    return {
        "schema_version": "l0_stage2_ordinary_third_bsp_refinement_audit_v1",
        "source_stage1_schema_version": stage1.get("schema_version"),
        "case_count": len(cases),
        "refined_trend_count": int(stage1.get("third_bsp_refined_trend_count", 0)),
        "rules": {
            "input": "stage1_after_landing_upgrade_a_splits",
            "scope": "only_ordinary_unchanged_parent_or_parent_residual_trends",
            "trigger": "internal_center_has_contradictory_third_buy_or_third_sell_against_stage1_direction",
            "split": "local_full_cover_by_3_5_7_odd_simple_walks",
            "not_done": "do_not_split_pending_gg_dd_overlap_groups_here",
        },
        "cases": cases,
        "stage1_summary": {
            "stage1_trend_count": stage1.get("stage1_trend_count"),
            "upgrade_a_split_trend_count": stage1.get("upgrade_a_split_trend_count"),
            "third_bsp_refined_trend_count": stage1.get("third_bsp_refined_trend_count"),
            "third_bsp_refinement_event_count": stage1.get("third_bsp_refinement_event_count"),
            "pending_ggdd_overlap_stage1_trend_count": stage1.get("pending_ggdd_overlap_stage1_trend_count"),
        },
    }


def render(payload: dict) -> str:
    cases = [dict(row) for row in payload.get("cases") or []]
    panel_w = 1540
    panel_h = 310
    width = panel_w
    height = max(360, 70 + panel_h * len(cases))
    ml, mr, mt, mb = 58, 36, 58, 44

    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0 ordinary parent/residual third-BSP refinement audit</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif}",
        ".info{position:fixed;z-index:2;left:10px;top:8px;background:#020617e8;border:1px solid #64748b;padding:9px 12px;border-radius:8px;line-height:1.55}",
        ".label{font-size:12px;font-weight:700}.tiny{font-size:10px}.caseTitle{font-size:14px;font-weight:800}",
        "</style></head><body>",
        (
            "<div class='info'>"
            f"普通父段/残留段三买卖精细审计：{payload.get('case_count', 0)}处；"
            f"拆出走势={payload.get('refined_trend_count', 0)}<br>"
            "A类复杂中枢拆分保持固定；这里只看红框这类普通段内部三买/三卖导致的局部拆分"
            "</div>"
        ),
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    for case in cases:
        y0 = 70 + int(case["case_id"]) * panel_h
        segments = [dict(row) for row in case.get("segments") or []]
        trends = [dict(row) for row in case.get("refined_trends") or []]
        center = dict(case.get("center") or {})
        event = dict(case.get("third_bsp_refinement_event") or {})
        xs = [int(seg["idx"]) for seg in segments] or [0, 1]
        ys = [float(seg["p1"]) for seg in segments] + [float(seg["p2"]) for seg in segments]
        if center:
            ys.extend([float(center.get("zd", min(ys))), float(center.get("zg", max(ys)))])
        for trend in trends:
            ys.extend([float(trend["start_price"]), float(trend["end_price"])])
        xmin, xmax = min(xs) - 1, max(xs)
        ymin, ymax = min(ys), max(ys)
        pad = (ymax - ymin) * 0.18 or 1
        ymin, ymax = ymin - pad, ymax + pad

        def sx(v: float) -> float:
            return ml + (float(v) - xmin) / (xmax - xmin or 1) * (panel_w - ml - mr)

        def sy(v: float) -> float:
            return y0 + mt + (ymax - float(v)) / (ymax - ymin or 1) * (panel_h - mt - mb)

        parts.append(
            f"<rect x='12' y='{y0+10}' width='{panel_w-24}' height='{panel_h-22}' "
            "fill='#020617' opacity='.55' stroke='#334155' stroke-width='1' rx='8'/>"
        )
        title = (
            f"Case {case['case_id']} {case['source_stage1_label']} "
            f"{event.get('bsp_type')} C{event.get('center_id')} "
            f"leave={event.get('leave_seg_idx')} pivot={event.get('pivot_seg_idx')}"
        )
        parts.append(f"<text x='24' y='{y0+34}' fill='#e2e8f0' class='caseTitle'>{escape(title)}</text>")

        # Original source interval as a faint red frame.
        x1 = sx(int(case["source_start_seg_idx"]) - 1)
        x2 = sx(int(case["source_end_seg_idx"]))
        parts.append(
            f"<rect x='{x1:.2f}' y='{y0+48:.2f}' width='{x2-x1:.2f}' height='{panel_h-98:.2f}' "
            "fill='none' stroke='#ef4444' stroke-width='2.2' stroke-dasharray='8 6' opacity='.75'/>"
        )

        # Center ZD/ZG band.
        if center:
            cx1 = sx(int(center.get("start_seg_idx", case["source_start_seg_idx"])) - 1)
            cx2 = sx(int(center.get("end_seg_idx", case["source_end_seg_idx"])))
            cy1 = sy(float(center.get("zg", ymax)))
            cy2 = sy(float(center.get("zd", ymin)))
            parts.append(
                f"<rect x='{cx1:.2f}' y='{cy1:.2f}' width='{cx2-cx1:.2f}' height='{max(3, cy2-cy1):.2f}' "
                "fill='#facc15' opacity='.18' stroke='#facc15' stroke-width='1.4'/>"
            )
            parts.append(
                f"<text x='{cx1+4:.2f}' y='{cy1-5:.2f}' fill='#facc15' class='tiny'>"
                f"C{center.get('center_id')} ZD/ZG</text>"
            )

        # Raw L0 segments.
        for seg in segments:
            idx = int(seg["idx"])
            color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
            parts.append(
                f"<line x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
                f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
                f"stroke='{color}' stroke-width='1.7' opacity='.82'/>"
            )
            if idx in {int(event.get("leave_seg_idx", -999)), int(event.get("pivot_seg_idx", -999))}:
                tag = "leave" if idx == int(event.get("leave_seg_idx", -999)) else "pivot"
                px, py = sx(idx), sy(float(seg["p2"]))
                parts.append(f"<circle cx='{px:.2f}' cy='{py:.2f}' r='5' fill='#fb7185'/>")
                parts.append(f"<text x='{px+7:.2f}' y='{py-7:.2f}' fill='#fb7185' class='tiny'>{tag} S{idx}</text>")

        # Refined child walks.
        for trend in trends:
            start_idx, end_idx = int(trend["start_seg_idx"]), int(trend["end_seg_idx"])
            start_seg = next((seg for seg in segments if int(seg["idx"]) == start_idx), None)
            end_seg = next((seg for seg in segments if int(seg["idx"]) == end_idx), None)
            if not start_seg or not end_seg:
                continue
            direction = str(trend.get("direction") or "")
            color = "#22d3ee" if direction == "up" else "#fb923c"
            parts.append(
                f"<line x1='{sx(start_idx-1):.2f}' y1='{sy(float(start_seg['p1'])):.2f}' "
                f"x2='{sx(end_idx):.2f}' y2='{sy(float(end_seg['p2'])):.2f}' "
                f"stroke='{color}' stroke-width='5.0' stroke-dasharray='12 7' opacity='.94'/>"
            )
            parts.append(
                f"<text x='{sx(start_idx-1)+4:.2f}' y='{sy(float(start_seg['p1']))-9:.2f}' "
                f"fill='{color}' class='label'>{escape(str(trend['label']))} {direction}({trend['segment_count']})</text>"
            )

    parts.append("</svg></body></html>")
    return "".join(parts)


def main() -> None:
    payload = build_payload()
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HTML_OUT.write_text(render(payload), encoding="utf-8")
    print(f"cases={payload['case_count']}")
    print(f"refined_trends={payload['refined_trend_count']}")
    print(f"json={JSON_OUT}")
    print(f"html={HTML_OUT}")


if __name__ == "__main__":
    main()
