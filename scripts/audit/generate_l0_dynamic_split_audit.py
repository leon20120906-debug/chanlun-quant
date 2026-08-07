from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


import argparse
import json
from html import escape
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "l0_trend_visualization"
DEFAULT_INPUT = OUT / "eurusd_l0_same_level_walks_latest_500.json"
DEFAULT_HTML_OUT = OUT / "eurusd_l0_dynamic_split_audit_latest_500.html"


def _seg_high(segment: Mapping[str, Any]) -> float:
    if segment.get("high") is not None:
        return float(segment["high"])
    return max(float(segment.get("p1", 0.0)), float(segment.get("p2", 0.0)))


def _seg_low(segment: Mapping[str, Any]) -> float:
    if segment.get("low") is not None:
        return float(segment["low"])
    return min(float(segment.get("p1", 0.0)), float(segment.get("p2", 0.0)))


def _direction(row: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> str:
    text = str(row.get("direction") or row.get("dir") or "").strip().lower()
    if text in {"up", "down"}:
        return text
    start_idx = int(row.get("start_seg_idx", row.get("begin_l0_seg_idx", 0)))
    end_idx = int(row.get("end_seg_idx", row.get("end_l0_seg_idx", start_idx)))
    start = segment_by_idx.get(start_idx)
    end = segment_by_idx.get(end_idx)
    if not start or not end:
        return "up"
    return "up" if float(end.get("p2", 0.0)) >= float(start.get("p1", 0.0)) else "down"


def _indices_from_range(start_idx: int, end_idx: int, segment_by_idx: Mapping[int, Mapping[str, Any]]) -> list[int]:
    return [idx for idx in range(int(start_idx), int(end_idx) + 1) if idx in segment_by_idx]


def _overlay_line(
    *,
    layer: int,
    row: Mapping[str, Any],
    label: str,
    color: str,
    dash: str,
    width_px: float,
    opacity: float,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    sx,
    sy,
    extra_class: str = "",
) -> str:
    start_idx = int(row.get("start_seg_idx", row.get("begin_l0_seg_idx", 0)))
    end_idx = int(row.get("end_seg_idx", row.get("end_l0_seg_idx", start_idx)))
    start_seg = segment_by_idx.get(start_idx)
    end_seg = segment_by_idx.get(end_idx)
    if start_seg is None or end_seg is None:
        return ""
    x1 = sx(float(row.get("effective_x1", start_idx - 1)))
    y1 = sy(float(row.get("effective_p1", start_seg.get("p1", _seg_low(start_seg)))))
    x2 = sx(float(row.get("effective_x2", end_idx)))
    y2 = sy(float(row.get("effective_p2", end_seg.get("p2", _seg_high(end_seg)))))
    attrs = f"data-layer='{layer}' class='overlay layer-{layer} {extra_class}'"
    return (
        f"<g {attrs}>"
        f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' "
        f"stroke='{color}' stroke-width='{width_px}' stroke-dasharray='{dash}' opacity='{opacity}'/>"
        f"<text x='{x1+3:.2f}' y='{y1-8:.2f}' fill='{color}' class='label'>{escape(label)}</text>"
        f"</g>"
    )


def _overlay_box(
    *,
    layer: int,
    start_idx: int,
    end_idx: int,
    label: str,
    color: str,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    sx,
    sy,
    opacity: float = 0.12,
    stroke_dash: str = "8 6",
) -> str:
    indices = _indices_from_range(start_idx, end_idx, segment_by_idx)
    if not indices:
        return ""
    rows = [segment_by_idx[idx] for idx in indices]
    low = min(_seg_low(row) for row in rows)
    high = max(_seg_high(row) for row in rows)
    x = sx(indices[0] - 1)
    y = sy(high)
    w = max(4.0, sx(indices[-1]) - x)
    h = max(4.0, sy(low) - y)
    return (
        f"<g data-layer='{layer}' class='overlay layer-{layer}'>"
        f"<rect x='{x:.2f}' y='{y:.2f}' width='{w:.2f}' height='{h:.2f}' "
        f"fill='{color}' opacity='{opacity}' stroke='{color}' stroke-width='1.2' stroke-dasharray='{stroke_dash}'/>"
        f"<text x='{x+3:.2f}' y='{y-6:.2f}' fill='{color}' class='tiny'>{escape(label)}</text>"
        f"</g>"
    )


def _stage_blocks_from_replacements(payload: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Apply red/mixed/third replacements in the same rough order as final assembly.

    This is only for dynamic visualization, not a trading rule implementation.
    """
    stage1 = [dict(row) for row in (payload.get("stage1") or {}).get("stage1_trends") or []]
    stage1.sort(key=lambda row: (int(row.get("start_seg_idx", 0)), int(row.get("stage1_trend_id", 0))))
    red_by_id = {
        int(row["source_stage1_trend_id"]): dict(row)
        for row in payload.get("red_parent_splits") or []
        if row.get("source_stage1_trend_id") is not None
    }
    replacements: dict[int, tuple[str, dict[str, Any]]] = {}
    for row in (payload.get("mixed_recomposition") or {}).get("mixed_recompositions") or []:
        for sid in row.get("source_stage1_trend_ids") or []:
            replacements[int(sid)] = ("mixed_recomposition", dict(row))
    for row in (payload.get("third_bsp_recomposition") or {}).get("third_bsp_recompositions") or []:
        for sid in row.get("source_stage1_trend_ids") or []:
            replacements[int(sid)] = ("third_bsp_recomposition", dict(row))

    rows: list[dict[str, Any]] = []
    emitted: set[tuple[str, int]] = set()
    for trend in stage1:
        sid = int(trend.get("stage1_trend_id", -1))
        if sid in red_by_id:
            split = red_by_id[sid]
            for block in split.get("split_blocks") or []:
                item = dict(block)
                item.setdefault("label", str(block.get("label") or f"G{len(rows)}"))
                item["source_layer"] = "ggdd_frozen_split"
                rows.append(item)
            continue
        if sid in replacements:
            layer, repl = replacements[sid]
            key_name = "mixed_recomposition_id" if layer == "mixed_recomposition" else "third_bsp_recomposition_id"
            key = (layer, int(repl.get(key_name, -1)))
            if key in emitted:
                continue
            emitted.add(key)
            for block in repl.get("split_blocks") or []:
                item = dict(block)
                item.setdefault("label", str(block.get("label") or f"R{len(rows)}"))
                item["source_layer"] = layer
                rows.append(item)
            continue
        item = dict(trend)
        item["source_layer"] = "stage1_original"
        rows.append(item)

    rows.sort(key=lambda row: (int(row.get("start_seg_idx", 0)), int(row.get("end_seg_idx", 0))))
    return rows


def render(payload: Mapping[str, Any]) -> str:
    segments = [dict(row) for row in payload.get("segments") or []]
    segment_by_idx = {int(row["idx"]): row for row in segments}
    xs = [int(row["idx"]) for row in segments]
    ys = [float(row.get("p1", 0.0)) for row in segments] + [float(row.get("p2", 0.0)) for row in segments]
    if not xs:
        raise SystemExit("payload has no segments")

    width, height = max(3200, len(segments) * 20), 1120
    ml, mr, mt, mb = 58, 54, 82, 72
    xmin, xmax = min(xs) - 1, max(xs)
    ymin, ymax = min(ys), max(ys)
    pad = (ymax - ymin) * 0.11 or 1.0
    ymin, ymax = ymin - pad, ymax + pad

    def sx(value: float) -> float:
        return ml + (float(value) - xmin) / (xmax - xmin or 1) * (width - ml - mr)

    def sy(value: float) -> float:
        return mt + (ymax - float(value)) / (ymax - ymin or 1) * (height - mt - mb)

    stage1_trends = [dict(row) for row in (payload.get("stage1") or {}).get("stage1_trends") or []]
    red_splits = [dict(row) for row in payload.get("red_parent_splits") or []]
    mixed_rows = [dict(row) for row in (payload.get("mixed_recomposition") or {}).get("mixed_recompositions") or []]
    third_rows = [dict(row) for row in (payload.get("third_bsp_recomposition") or {}).get("third_bsp_recompositions") or []]
    repairs = [dict(row) for row in payload.get("final_assembly_repairs") or []]
    final_units = [dict(row) for row in payload.get("final_units") or []]
    reconstructed = _stage_blocks_from_replacements(payload, segment_by_idx)

    steps = [
        {
            "title": "0 原始 L0 线段",
            "desc": "只看输入的 500 根 L0 seg，不做任何走势切分。",
            "hook": "输入数据 segments",
        },
        {
            "title": "1 初步父走势",
            "desc": "先找状态机中枢，再按中枢方向关系得到父走势。这里是后续所有拆分的边界基础。",
            "hook": "detect_non_overlapping_l0_centers -> classify_l0_stateful_center_preliminary_trends",
        },
        {
            "title": "2 父走势内部重扫 + A类复杂中枢",
            "desc": "在每个父走势里单独重扫 3-seg 中枢；segment_count >= 9 的中枢先拆成同级别简单走势。",
            "hook": "rescan_l0_centers_within_preliminary_trends -> audit_l0_complex_center_simple_walk_splits -> build_l0_stage1_same_level_trends_after_upgrade_a",
        },
        {
            "title": "3 B类 GG/DD 重叠冻结拆分",
            "desc": "只对仍标记 GG/DD 重叠的父段/残段拆分；已完成的 A 类子走势不再回头重判。",
            "hook": "split_l0_stage1_pending_ggdd_parent_trends",
        },
        {
            "title": "4 非冻结碎片重组",
            "desc": "对非冻结的小残段、三买三卖相关碎片做局部重组；冻结块不动。",
            "hook": "audit_l0_stage3_mixed_fragment_recomposition / audit_l0_stage4_non_frozen_third_bsp_recomposition",
        },
        {
            "title": "5 最终装配修复",
            "desc": "补齐未覆盖 gap，吸收 1-2 根短 gap，并对 1seg residual 与相邻非冻结走势做局部重切。你截图里的问题主要在这一层。",
            "hook": "_build_l0_same_level_final_units -> _absorb_short_uncovered_gap_residual_units -> _merge_same_direction_walk_residual_units -> _rebalance_one_segment_residual_units_with_neighbors",
        },
        {
            "title": "6 最终 L0 同级别走势 / L1 映射范围",
            "desc": "最终可接受的虚线走势；当前 L1 直接按这些 final_units 映射，不再额外改端点。",
            "hook": "confirm_l1_segments_from_l0_same_level_walks",
        },
    ]

    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>L0 dynamic split audit</title>",
        "<style>",
        "body{margin:0;background:#07111f;color:#e5e7eb;font-family:Arial,'Microsoft YaHei',sans-serif;overflow:auto}",
        ".panel{position:fixed;z-index:10;left:10px;top:8px;width:780px;max-height:94vh;overflow:auto;background:#020617ee;border:1px solid #64748b;border-radius:10px;padding:10px 12px;box-shadow:0 8px 28px #0008}",
        ".btn{cursor:pointer;background:#1e293b;color:#e2e8f0;border:1px solid #64748b;border-radius:7px;padding:5px 8px;margin:2px;font-weight:700}",
        ".btn.active{background:#0891b2;color:#fff;border-color:#67e8f9}",
        ".muted{color:#94a3b8}.small{font-size:12px;line-height:1.55}.label{font-size:11px;font-weight:900}.tiny{font-size:9px;font-weight:800}",
        ".repair{border-top:1px solid #334155;margin-top:6px;padding-top:5px}.legend span{display:inline-block;margin-right:12px}",
        ".overlay{display:none}.raw{opacity:.68}",
        "</style></head><body>",
        "<div class='panel'>",
        "<div style='font-size:18px;font-weight:900'>L0 动态划分审计（按步骤看怎么拆到最终结果）</div>",
        f"<div class='small muted'>segments={len(segments)}；final_units={len(final_units)}；red/GGDD={len(red_splits)}；mixed={len(mixed_rows)}；thirdBSP={len(third_rows)}；repairs={len(repairs)}</div>",
        "<div id='buttons'></div>",
        "<div style='margin:6px 0'><button class='btn' onclick='prevStep()'>上一步</button><button class='btn' onclick='nextStep()'>下一步</button><button class='btn' onclick='togglePlay()' id='playBtn'>播放</button> <label class='small'><input type='checkbox' id='cumulative' onchange='renderStep()'> 累积显示</label></div>",
        "<div id='stepText' class='small'></div>",
        "<div class='legend small'><span style='color:#94a3b8'>灰=父/原始块</span><span style='color:#22d3ee'>青=up</span><span style='color:#fb923c'>橙=down</span><span style='color:#fb7185'>粉=修复/重切</span><span style='color:#a78bfa'>紫=residual/gap</span></div>",
        "<div id='repairText' class='small repair'></div>",
        "</div>",
        f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg'>",
        f"<rect width='{width}' height='{height}' fill='#07111f'/>",
    ]

    # Raw L0 segments.
    for seg in segments:
        idx = int(seg["idx"])
        color = "#34d399" if float(seg["p2"]) >= float(seg["p1"]) else "#ff4d6d"
        parts.append(
            f"<line class='raw' x1='{sx(idx-1):.2f}' y1='{sy(float(seg['p1'])):.2f}' "
            f"x2='{sx(idx):.2f}' y2='{sy(float(seg['p2'])):.2f}' "
            f"stroke='{color}' stroke-width='1.35'/>"
        )

    # Step 1: preliminary parent trends.
    for row in payload.get("preliminary_trends") or []:
        direction = _direction(row, segment_by_idx)
        color = "#94a3b8"
        label = f"P{row.get('trend_id', row.get('parent_trend_id','?'))} {direction}({row.get('segment_count','')})"
        parts.append(_overlay_line(layer=1, row=row, label=label, color=color, dash="10 7", width_px=3.0, opacity=0.78, segment_by_idx=segment_by_idx, sx=sx, sy=sy))

    # Step 2: stage1 trends after upgrade-A.
    for row in stage1_trends:
        direction = _direction(row, segment_by_idx)
        color = "#22d3ee" if direction == "up" else "#fb923c"
        if str(row.get("source_type")) in {"parent_residual", "unchanged_parent"}:
            color = "#cbd5e1"
        label = f"S1 {row.get('label','')} {direction}({row.get('segment_count','')}) {row.get('source_type','')}"
        parts.append(_overlay_line(layer=2, row=row, label=label, color=color, dash="9 6", width_px=3.2, opacity=0.86, segment_by_idx=segment_by_idx, sx=sx, sy=sy))

    # Step 3: red pending source boxes and split blocks.
    for split in red_splits:
        parts.append(_overlay_box(layer=3, start_idx=int(split["source_start_seg_idx"]), end_idx=int(split["source_end_seg_idx"]), label=f"GG/DD source {split.get('source_stage1_label','')}", color="#fb7185", segment_by_idx=segment_by_idx, sx=sx, sy=sy, opacity=0.08, stroke_dash="6 5"))
        for block in split.get("split_blocks") or []:
            direction = _direction(block, segment_by_idx)
            color = "#22d3ee" if direction == "up" else "#fb923c"
            label = f"B {block.get('label','')} {direction}({block.get('segment_count','')})"
            parts.append(_overlay_line(layer=3, row=block, label=label, color=color, dash="10 5", width_px=5.0, opacity=0.95, segment_by_idx=segment_by_idx, sx=sx, sy=sy))

    # Step 4: mixed / third-BSP recomposition blocks.  If none, reconstructed current blocks are faintly shown.
    for item in [*mixed_rows, *third_rows]:
        layer_name = "mixed" if item in mixed_rows else "third"
        for block in item.get("split_blocks") or []:
            direction = _direction(block, segment_by_idx)
            color = "#fde047" if layer_name == "mixed" else "#facc15"
            label = f"{layer_name} {block.get('label','')} {direction}({block.get('segment_count','')})"
            parts.append(_overlay_line(layer=4, row=block, label=label, color=color, dash="15 6", width_px=4.8, opacity=0.95, segment_by_idx=segment_by_idx, sx=sx, sy=sy))
    if not mixed_rows and not third_rows:
        for row in reconstructed:
            direction = _direction(row, segment_by_idx)
            color = "#22d3ee" if direction == "up" else "#fb923c"
            label = f"carry {row.get('label','')} {direction}({row.get('segment_count','')})"
            parts.append(_overlay_line(layer=4, row=row, label=label, color=color, dash="8 7", width_px=2.6, opacity=0.32, segment_by_idx=segment_by_idx, sx=sx, sy=sy))

    # Step 5: repairs.
    for repair_id, repair in enumerate(repairs):
        if repair.get("source_range"):
            s, e = repair["source_range"]
            parts.append(_overlay_box(layer=5, start_idx=int(s), end_idx=int(e), label=f"repair src {repair_id} {repair.get('repair_type','')}", color="#fb7185", segment_by_idx=segment_by_idx, sx=sx, sy=sy, opacity=0.10, stroke_dash="4 4"))
        if repair.get("absorbed_gap_start_seg_idx") is not None:
            s = int(repair["absorbed_gap_start_seg_idx"])
            e = int(repair["absorbed_gap_end_seg_idx"])
            parts.append(_overlay_box(layer=5, start_idx=s, end_idx=e, label=f"absorbed gap {s}-{e}", color="#a78bfa", segment_by_idx=segment_by_idx, sx=sx, sy=sy, opacity=0.16, stroke_dash="4 3"))
        for pos, rng in enumerate(repair.get("replacement_ranges") or []):
            s, e = int(rng[0]), int(rng[1])
            fake = {"start_seg_idx": s, "end_seg_idx": e, "direction": (repair.get("replacement_directions") or [""])[pos] if pos < len(repair.get("replacement_directions") or []) else ""}
            direction = _direction(fake, segment_by_idx)
            color = "#22d3ee" if direction == "up" else "#fb7185"
            label = f"repair {repair_id}.{pos} {direction}({(repair.get('replacement_segment_counts') or [''])[pos] if pos < len(repair.get('replacement_segment_counts') or []) else ''})"
            parts.append(_overlay_line(layer=5, row=fake, label=label, color=color, dash="5 4", width_px=5.2, opacity=0.98, segment_by_idx=segment_by_idx, sx=sx, sy=sy))

    # Step 6: final units.
    for unit in final_units:
        direction = _direction(unit, segment_by_idx)
        color = "#22d3ee" if direction == "up" else "#f59e0b"
        dash = "10 4"
        width_px = 5.2
        if str(unit.get("unit_type")) != "walk":
            color, dash, width_px = "#a78bfa", "4 4", 3.8
        if "one_seg_residual" in str(unit.get("source_layer") or ""):
            color = "#22d3ee" if direction == "up" else "#fb7185"
        if str(unit.get("source_layer") or "") == "terminal_extreme_rebalance":
            color = "#06b6d4" if direction == "up" else "#ef4444"
            dash = "13 4"
            width_px = 5.4
        if str(unit.get("source_layer") or "") == "terminal_effective_endpoint_merge":
            color = "#14b8a6" if direction == "up" else "#f97316"
            dash = "16 5"
            width_px = 5.5
        label = f"F{unit.get('final_unit_id')} {unit.get('label','')} {direction}({unit.get('segment_count','')}) {unit.get('source_layer','')}"
        parts.append(_overlay_line(layer=6, row=unit, label=label, color=color, dash=dash, width_px=width_px, opacity=0.98, segment_by_idx=segment_by_idx, sx=sx, sy=sy))

    steps_json = json.dumps(steps, ensure_ascii=False)
    repair_summary = []
    for idx, repair in enumerate(repairs):
        repair_summary.append({
            "id": idx,
            "type": repair.get("repair_type", "gap_absorb"),
            "source": repair.get("source_range") or [repair.get("absorbed_gap_start_seg_idx"), repair.get("absorbed_gap_end_seg_idx")],
            "labels": repair.get("source_labels") or [repair.get("target_label", "")],
            "replacement": repair.get("replacement_ranges") or [[repair.get("target_start_seg_idx"), repair.get("target_end_seg_idx")]],
            "directions": repair.get("replacement_directions") or [],
            "counts": repair.get("replacement_segment_counts") or [],
        })
    repair_json = json.dumps(repair_summary, ensure_ascii=False)
    parts.extend([
        "</svg>",
        "<script>",
        f"const STEPS = {steps_json};",
        f"const REPAIRS = {repair_json};",
        "let currentStep=0; let timer=null;",
        "function makeButtons(){const box=document.getElementById('buttons'); box.innerHTML=''; STEPS.forEach((s,i)=>{const b=document.createElement('button'); b.className='btn'; b.textContent=s.title; b.onclick=()=>setStep(i); box.appendChild(b);});}",
        "function renderStep(){const cumulative=document.getElementById('cumulative').checked; document.querySelectorAll('.overlay').forEach(el=>{const layer=Number(el.dataset.layer||0); el.style.display=(cumulative ? layer<=currentStep && layer>0 : layer===currentStep) ? 'inline' : 'none';}); document.querySelectorAll('#buttons .btn').forEach((b,i)=>b.classList.toggle('active', i===currentStep)); const s=STEPS[currentStep]; document.getElementById('stepText').innerHTML='<b>'+s.title+'</b><br>'+s.desc+'<br><span class=muted>修改入口：'+s.hook+'</span>'; const rep=document.getElementById('repairText'); if(currentStep===5){rep.innerHTML='<b>最终装配修复明细</b><br>'+REPAIRS.map(r=>'#'+r.id+' '+r.type+' source='+JSON.stringify(r.source)+' labels='+JSON.stringify(r.labels)+' -> '+JSON.stringify(r.replacement)+' dir='+JSON.stringify(r.directions)+' count='+JSON.stringify(r.counts)).join('<br>');} else {rep.innerHTML='提示：切换到第5步可看短残段/1seg residual 是怎样被重切的。';}}",
        "function setStep(i){currentStep=Math.max(0,Math.min(STEPS.length-1,i)); renderStep();}",
        "function nextStep(){setStep(currentStep+1)} function prevStep(){setStep(currentStep-1)}",
        "function togglePlay(){const btn=document.getElementById('playBtn'); if(timer){clearInterval(timer); timer=null; btn.textContent='播放'; return;} btn.textContent='暂停'; timer=setInterval(()=>{if(currentStep>=STEPS.length-1){setStep(0)}else{nextStep()}},1200);}",
        "makeButtons(); renderStep();",
        "</script></body></html>",
    ])
    return "".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate dynamic L0 same-level split audit HTML.")
    parser.add_argument("--input-json", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--html-out", type=Path, default=DEFAULT_HTML_OUT)
    args = parser.parse_args()
    payload = json.loads(args.input_json.read_text(encoding="utf-8"))
    args.html_out.parent.mkdir(parents=True, exist_ok=True)
    args.html_out.write_text(render(payload), encoding="utf-8")
    print(f"html={args.html_out}")


if __name__ == "__main__":
    main()
