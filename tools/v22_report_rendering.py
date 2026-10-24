"""Standalone render helpers for V22 full-history reports.

This module contains presentation-only code.  It deliberately has no input
directory, environment, MT5, or batch-runner configuration so V22 reports do
not depend on an older ``var/`` tree.
"""
from __future__ import annotations

import json
from html import escape
from typing import Any, Mapping, Sequence

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _direction(row: Mapping[str, Any]) -> str:
    token = str(row.get("direction") or row.get("dir") or "").strip().lower()
    if token in {"up", "down"}:
        return token
    return "up" if _float(row.get("p2")) >= _float(row.get("p1")) else "down"


def _roots(row: Mapping[str, Any]) -> list[int]:
    values = row.get("source_root_l0_segment_indices") or row.get("source_l0_segment_indices") or []
    result: list[int] = []
    for value in values:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    if not result and row.get("idx") is not None:
        try:
            result.append(int(row["idx"]))
        except (TypeError, ValueError):
            pass
    return result


def compact_ranges(values: Sequence[int]) -> str:
    ordered = sorted({int(value) for value in values})
    if not ordered:
        return "—"
    ranges: list[str] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value == previous + 1:
            previous = value
            continue
        ranges.append(str(start) if start == previous else f"{start}–{previous}")
        start = previous = value
    ranges.append(str(start) if start == previous else f"{start}–{previous}")
    return ", ".join(ranges)


def _unit_status(unit: Mapping[str, Any], formal_ids: set[int]) -> str:
    unit_id = int(unit.get("final_unit_id", -1))
    if bool(unit.get("recursive_projection_blocked")):
        return "blocked"
    kind = str(unit.get("unit_type") or "")
    if kind == "boundary_pending":
        return "pending"
    if kind == "historical_prefix_residual":
        return "excluded"
    if kind == "residual":
        return "residual"
    if unit_id in formal_ids:
        return "formal"
    if kind == "walk":
        return "diagnostic"
    return kind or "other"


def _extract_centers(
    unit: Mapping[str, Any], audit_row: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    raw = list((audit_row or {}).get("centers") or [])
    if not raw:
        raw = list((unit.get("l0_whole_priority_role_facts") or {}).get("centers") or [])
    centers: list[dict[str, Any]] = []
    for index, center in enumerate(raw):
        if not isinstance(center, Mapping):
            continue
        members: list[int] = []
        for value in center.get("segment_indices") or center.get("member_global_indices") or []:
            try:
                members.append(int(value))
            except (TypeError, ValueError):
                continue
        if members:
            centers.append(
                {
                    "center_id": int(center.get("center_id", index)),
                    "member_global_indices": members,
                    "dd": _float(center.get("dd")),
                    "gg": _float(center.get("gg")),
                    "zd": _float(center.get("zd")),
                    "zg": _float(center.get("zg")),
                }
            )
    return centers


def _projection_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        roots = _roots(row)
        result.append(
            {
                "idx": int(row.get("idx") or 0),
                "name": str(row.get("name") or ""),
                "p1": _float(row.get("p1")),
                "p2": _float(row.get("p2")),
                "direction": _direction(row),
                "is_sure": row.get("is_sure"),
                "source_root_l0_segment_indices": roots,
                "global_start": min(roots) if roots else None,
                "global_end": max(roots) if roots else None,
                "source_final_unit_id": row.get("source_final_unit_id"),
                "source_final_unit_label": str(row.get("source_final_unit_label") or ""),
            }
        )
    return result


def _pending_rows(
    entry: Mapping[str, Any], local_to_roots: Mapping[int, list[int]]
) -> list[dict[str, Any]]:
    payload = entry.get("payload") or {}
    result: list[dict[str, Any]] = []
    for unit in payload.get("final_units") or []:
        if not isinstance(unit, Mapping):
            continue
        kind = str(unit.get("unit_type") or "")
        if kind not in {"boundary_pending", "historical_prefix_residual", "residual"}:
            continue
        local = [int(value) for value in unit.get("segment_indices") or []]
        roots = [root for index in local for root in local_to_roots.get(index, [index])]
        result.append(
            {
                "level": str(entry.get("level") or ""),
                "next_level": str(entry.get("next_level") or ""),
                "unit_type": kind,
                "status": "pending" if kind == "boundary_pending" else kind,
                "start_seg_idx": int(unit.get("start_seg_idx") or (local[0] if local else 0)),
                "end_seg_idx": int(unit.get("end_seg_idx") or (local[-1] if local else 0)),
                "segment_indices": local,
                "global_start": min(roots) if roots else None,
                "global_end": max(roots) if roots else None,
                "start_price": _float(unit.get("start_price")),
                "end_price": _float(unit.get("end_price")),
                "direction": _direction(unit),
                "reason": str(
                    unit.get("boundary_pending_reason")
                    or unit.get("historical_prefix_original_boundary_pending_reason")
                    or ""
                ),
                "forming_core_start_seg_idx": unit.get("forming_core_start_seg_idx"),
                "forming_core_end_seg_idx": unit.get("forming_core_end_seg_idx"),
                "completion_evidence": str(unit.get("completion_evidence") or ""),
                "candidate_formed": unit.get("candidate_formed"),
            }
        )
    return result


def summarize_levels(report: Mapping[str, Any]) -> dict[str, Any]:
    """Return the small, stable summary consumed by V22 runners."""
    forming: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    pending_counts: dict[str, int] = {}
    for entry in report.get("levels") or []:
        payload = entry.get("payload") or {}
        next_level = str(entry.get("next_level") or "")
        if next_level:
            raw_count = entry.get("output_segment_count")
            counts[next_level] = int(raw_count) if raw_count is not None else len(
                entry.get("formal_next_segments") or []
            )
        level = str(entry.get("level") or "")
        if level:
            pending_counts[level] = int(
                (entry.get("validation") or {}).get("boundary_pending_count") or 0
            )
        for unit in payload.get("final_units") or []:
            kind = str(unit.get("unit_type") or "")
            item = {
                "level": level,
                "range": [
                    int(unit.get("start_seg_idx") or 0),
                    int(unit.get("end_seg_idx") or 0),
                ],
                "reason": str(unit.get("boundary_pending_reason") or unit.get("issue_types") or ""),
                "forming_core": [
                    unit.get("forming_core_start_seg_idx"),
                    unit.get("forming_core_end_seg_idx"),
                ],
            }
            if kind == "boundary_pending":
                forming.append(item)
            elif kind in {"residual", "historical_prefix_residual"}:
                residuals.append(item)
    return {
        "formal_counts": counts,
        "pending_counts": pending_counts,
        "forming": forming,
        "residuals": residuals,
    }


def chart_payload(
    *,
    symbol: str,
    source: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    report: Mapping[str, Any],
    bundle: Mapping[str, Any],
    contract: Mapping[str, Any],
    summary: Mapping[str, Any],
    previous: Mapping[str, Any] | None,
    elapsed: float,
    revision: str,
    rule_version: str,
) -> dict[str, Any]:
    """Build renderer data from the current V22 result only.

    ``previous`` remains in the signature for caller compatibility; V22 does
    not render a V19/V21 comparison.
    """
    del previous
    levels = [dict(entry) for entry in report.get("levels") or []]
    l0_entry = levels[0] if levels else {}
    l0_payload = l0_entry.get("payload") or {}
    formal = _projection_rows(l0_entry.get("formal_next_segments") or [])
    formal_ids = {
        int(row["source_final_unit_id"])
        for row in formal
        if row.get("source_final_unit_id") is not None
    }
    audit = audit_final_same_level_walks(l0_payload)
    audit_rows = {
        int(row["final_unit_id"]): dict(row)
        for row in audit.get("unit_audits") or []
        if isinstance(row, Mapping) and row.get("final_unit_id") is not None
    }
    units: list[dict[str, Any]] = []
    for unit in l0_payload.get("final_units") or []:
        if not isinstance(unit, Mapping):
            continue
        local = [int(value) for value in unit.get("segment_indices") or []]
        unit_id = int(unit.get("final_unit_id", -1))
        units.append(
            {
                "final_unit_id": unit_id,
                "label": str(unit.get("label") or f"U{unit_id}"),
                "unit_type": str(unit.get("unit_type") or ""),
                "status": _unit_status(unit, formal_ids),
                "direction": _direction(unit),
                "start_seg_idx": int(unit.get("start_seg_idx") or (local[0] if local else 0)),
                "end_seg_idx": int(unit.get("end_seg_idx") or (local[-1] if local else 0)),
                "segment_indices": local,
                "segment_count": int(unit.get("segment_count") or len(local)),
                "start_price": _float(unit.get("start_price")),
                "end_price": _float(unit.get("end_price")),
                "projects_to_formal_l1": unit_id in formal_ids,
                "reason": str(
                    unit.get("recursive_projection_block_reason")
                    or unit.get("boundary_pending_reason")
                    or unit.get("historical_prefix_original_boundary_pending_reason")
                    or ""
                ),
                "completion_evidence": str(unit.get("completion_evidence") or ""),
                "forming_core_start_seg_idx": unit.get("forming_core_start_seg_idx"),
                "forming_core_end_seg_idx": unit.get("forming_core_end_seg_idx"),
                "centers": _extract_centers(unit, audit_rows.get(unit_id)),
            }
        )
    segments = [
        {
            "idx": int(row["idx"]),
            "t1": str(row.get("t1") or ""),
            "t2": str(row.get("t2") or ""),
            "p1": _float(row.get("p1")),
            "p2": _float(row.get("p2")),
            "low": _float(row.get("low"), min(_float(row.get("p1")), _float(row.get("p2")))),
            "high": _float(row.get("high"), max(_float(row.get("p1")), _float(row.get("p2")))),
            "direction": _direction(row),
            "is_sure": row.get("is_sure"),
        }
        for row in rows
    ]
    local_to_roots = {int(row["idx"]): [int(row["idx"])] for row in rows}
    higher: dict[str, list[dict[str, Any]]] = {}
    pending: list[dict[str, Any]] = []
    previous_next = [dict(row) for row in (l0_entry.get("next_segments") or [])]
    for index, entry in enumerate(levels):
        mapping = local_to_roots if index == 0 else {
            int(row["idx"]): [int(value) for value in row.get("source_root_l0_segment_indices") or []]
            for row in previous_next
        }
        higher[str(entry.get("next_level") or "")] = _projection_rows(
            entry.get("formal_next_segments") or entry.get("next_segments") or []
        )
        pending.extend(_pending_rows(entry, mapping))
        previous_next = [dict(row) for row in (entry.get("next_segments") or [])]
    bundle_levels = bundle.get("levels") or {}
    level_counts = {
        level: len((bundle_levels.get(level) or {}).get("segments") or [])
        for level in ("L0", "L1", "L2", "L3", "L4")
    }
    center_counts = {
        level: int((bundle.get("mt5_centers_by_level") or {}).get(level, {}).get("center_count") or 0)
        for level in ("L0", "L1", "L2", "L3", "L4")
    }
    first = segments[0] if segments else {}
    last = segments[-1] if segments else {}
    return {
        "symbol": symbol,
        "timeframe": str(source.get("base_level") or "1M"),
        "source_label": str(source.get("source_label") or "保存的全历史 L0 输入；V22 离线重算"),
        "source_time_start": source.get("first_selected_seg") or first.get("t1"),
        "source_time_end": source.get("last_selected_seg") or last.get("t2"),
        "selected_seg_count": len(segments),
        "all_seg_count": source.get("source_segments_total", len(segments)),
        "bar_count": source.get("bar_count"),
        "algorithm_revision": revision,
        "rule_version": rule_version,
        "elapsed_seconds": elapsed,
        "contract_passed": bool(contract.get("passed")),
        "contract_errors": list(contract.get("errors") or []),
        "segments": segments,
        "walks": units,
        "l1_segments": formal,
        "higher": higher,
        "pending": pending,
        "centers": [center for unit in units for center in unit.get("centers") or []],
        "counts": {
            "l0_segments": level_counts["L0"],
            "l0_walks": sum(1 for unit in units if unit["unit_type"] == "walk"),
            "l1_formal": level_counts["L1"],
            "l2_formal": level_counts["L2"],
            "l3_formal": level_counts["L3"],
            "l4_formal": level_counts["L4"],
            "pending": sum(1 for item in pending if item["status"] == "pending"),
            "centers_l0": center_counts["L0"],
        },
        "bundle_segments": level_counts,
        "bundle_centers": center_counts,
        "summary": dict(summary),
        "validation": {
            "contract_passed": bool(contract.get("passed")),
            "exact_once": True,
            "rule_version": rule_version,
        },
        "validation_note": "V22 全量 L0→L4 划分；未发布 MT5 文件。",
    }


def render_symbol_html(data: Mapping[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>V22 L0→L4 划分</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#29445e;--text:#e8f0f8;--muted:#9bb0c3;--up:#39d98a;--down:#ff6b7a;--l1:#5bb8ff;--l2:#f59e0b;--l3:#e879f9;--l4:#f8fafc;--pending:#ffd166;--blocked:#ff405c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 "Times New Roman","KaiTi","STKaiti","楷体",serif}.wrap{max-width:1780px;margin:auto;padding:18px}h1{margin:0;font-size:25px}h2{margin:0 0 9px;font-size:18px}.sub{color:var(--muted);margin:6px 0 14px}.banner{background:#102338;border:1px solid #35617e;border-radius:10px;padding:11px 13px;margin:10px 0}.metrics{display:grid;grid-template-columns:repeat(9,minmax(90px,1fr));gap:8px;margin:10px 0}.metric,.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px}.metric{padding:9px 11px}.metric span{display:block;color:var(--muted);font-size:12px}.metric b{font:21px "Times New Roman",serif}.panel{padding:14px;margin:12px 0}.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:8px}.toolbar button,.toggle{border:1px solid #355873;background:#102338;color:#dceafa;padding:7px 10px;border-radius:8px;cursor:pointer;font-family:inherit}.toolbar button.active{border-color:var(--up);color:var(--up)}#rangeBtns{display:inline-flex;gap:8px;flex-wrap:wrap}#chartWrap{position:relative;width:100%;height:620px;overflow:hidden;border:1px solid var(--line);border-radius:8px;background:#071521}canvas{display:block;width:100%;height:100%;touch-action:none;cursor:crosshair}#tooltip{display:none;position:absolute;z-index:3;pointer-events:none;min-width:240px;max-width:360px;padding:8px 10px;background:rgba(8,18,30,.94);border:1px solid #4e7894;border-radius:6px;font-size:12px}.legend{display:flex;gap:13px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin-top:8px}.swatch{display:inline-block;width:18px;height:4px;margin-right:5px;vertical-align:3px}.ok{color:var(--up)}.bad{color:var(--blocked)}table{width:100%;border-collapse:collapse}th,td{padding:7px 8px;border-bottom:1px solid #223b52;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:500;position:sticky;top:0;background:#0d1b2a}.table-scroll{overflow:auto;max-height:420px}tbody tr{cursor:pointer}tbody tr:hover{background:#123047}.status-formal{color:var(--l1)}.status-pending{color:var(--pending);font-weight:700}.status-blocked{color:var(--blocked);font-weight:700}.status-excluded,.status-residual{color:var(--muted)}a{color:#7acdf2}@media(max-width:1280px){.metrics{grid-template-columns:repeat(5,minmax(100px,1fr))}}
</style></head><body><main class="wrap">
<h1 id="title"></h1><div class="sub" id="provenance"></div><div class="banner" id="banner"></div><section class="metrics" id="metrics"></section>
<section class="panel"><div class="toolbar"><div id="rangeBtns"></div><button id="allBtn">全部</button><label class="toggle"><input id="showL0" type="checkbox" checked> L0细线</label><label class="toggle"><input id="showL1" type="checkbox" checked> 分析L1</label><label class="toggle"><input id="showL2" type="checkbox" checked> 分析L2</label><label class="toggle"><input id="showL3" type="checkbox" checked> 分析L3</label><label class="toggle"><input id="showL4" type="checkbox" checked> 分析L4</label><label class="toggle"><input id="showCenters" type="checkbox" checked> 中枢</label><label class="toggle"><input id="showPending" type="checkbox" checked> 生成中/残段</label><label class="toggle"><input id="showBounds" type="checkbox" checked> 走势边界</label><span class="sub" id="viewText"></span></div><div id="chartWrap"><canvas id="chart"></canvas><div id="tooltip"></div></div><div class="legend"><span><i class="swatch" style="background:#34d399"></i>L0上</span><span><i class="swatch" style="background:#f87171"></i>L0下</span><span><i class="swatch" style="background:#5bb8ff"></i>正式L1</span><span><i class="swatch" style="background:#f59e0b"></i>L2</span><span><i class="swatch" style="background:#e879f9"></i>L3</span><span><i class="swatch" style="background:#f8fafc"></i>L4</span><span><i class="swatch" style="background:#ffd166"></i>生成中</span><span><i class="swatch" style="background:rgba(31,157,104,.7)"></i>中枢[ZD,ZG]</span></div></section>
<section class="panel"><div style="display:flex;justify-content:space-between;align-items:end"><h2>L0 最终 unit</h2><span class="sub" id="rowCount"></span></div><div class="table-scroll"><table><thead><tr><th>unit</th><th>类型/状态</th><th>方向</th><th>seg范围</th><th>段数</th><th>价格</th><th>投影正式L1</th><th>形成核/完成证据</th></tr></thead><tbody id="walkRows"></tbody></table></div></section>
<section class="panel"><h2>本页口径</h2><p>V22 保存全历史 L0 输入统一递归至 L4。滚轮缩放、拖动平移、点表定位；数据嵌入本页，可离线查看。未发布 MT5 文件。</p><p id="links"></p></section></main>
<script id="chartData" type="application/json">__PAYLOAD__</script><script>
(()=>{const D=JSON.parse(document.getElementById('chartData').textContent),segs=[...(D.segments||[])].sort((a,b)=>+a.idx-+b.idx),idxPos=new Map(segs.map((s,i)=>[+s.idx,i])),walks=[...(D.walks||[])].sort((a,b)=>+a.start_seg_idx-+b.start_seg_idx),higher=D.higher||{},pending=D.pending||[],centers=D.centers||[],canvas=document.getElementById('chart'),wrap=document.getElementById('chartWrap'),tip=document.getElementById('tooltip'),ctx=canvas.getContext('2d');
const esc=s=>String(s??'').replace(/[&<>\"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[c])),fmt=(v,n=2)=>v!=null&&Number.isFinite(+v)?(+v).toLocaleString('en-US',{maximumFractionDigits:n}):'—',dir=v=>String(v||'').toLowerCase().includes('up')?'上':String(v||'').toLowerCase().includes('down')?'下':String(v||'—'),C={...(D.counts||{}),l0_segments:D.bundle_segments?.L0,l1_formal:D.bundle_segments?.L1,l2_formal:D.bundle_segments?.L2,l3_formal:D.bundle_segments?.L3,l4_formal:D.bundle_segments?.L4,centers_l0:D.bundle_centers?.L0},passed=D.contract_passed;
document.title=`${D.symbol} ${D.timeframe||'1M'} · V22 L0→L4 划分`;document.getElementById('title').textContent=`${D.symbol} ${D.timeframe||'1M'}：L0 → L4 划分检查 · V22`;document.getElementById('provenance').textContent=`数据源：${D.source_label||'—'}　区间：${D.source_time_start||'—'} 至 ${D.source_time_end||'—'}　规则：${D.rule_version||'—'}`;
const forming=(D.summary?.forming||[]).map(x=>`${x.level} ${x.range[0]}–${x.range[1]}`).join('；')||'无';document.getElementById('banner').innerHTML=`<b>V22 结构校验：</b><span class="${passed?'ok':'bad'}">${passed?'通过':'阻断'}</span>　正式线段 L0/L1/L2/L3/L4 = ${fmt(C.l0_segments,0)} / ${fmt(C.l1_formal,0)} / ${fmt(C.l2_formal,0)} / ${fmt(C.l3_formal,0)} / ${fmt(C.l4_formal,0)}<br>图中叠层沿用分析报告的诊断编号；正式汇总以 bundle 为准。<br>生成中范围：${esc(forming)}${D.contract_errors?.length?`<br><span class="bad">${esc(D.contract_errors.join('；'))}</span>`:''}<br>${esc(D.validation_note||'')}`;
const cards=[['输入 L0',fmt(D.selected_seg_count,0)],['L0 走势',fmt(C.l0_walks,0)],['正式 L1',fmt(C.l1_formal,0)],['正式 L2',fmt(C.l2_formal,0)],['正式 L3',fmt(C.l3_formal,0)],['正式 L4',fmt(C.l4_formal,0)],['生成中',fmt(C.pending,0)],['L0 中枢',fmt(C.centers_l0,0)],['耗时',`${fmt(D.elapsed_seconds,2)} 秒`]];document.getElementById('metrics').innerHTML=cards.map(x=>`<div class="metric"><span>${esc(x[0])}</span><b>${esc(x[1])}</b></div>`).join('');document.getElementById('links').innerHTML=`同目录：<a href="combined.html">L0–L4 组合 SVG</a> · <a href="result.json">结果 JSON</a> · <a href="analysis_report.json">分析报告</a> · <a href="input.json">${esc(D.selected_seg_count)} 段输入</a> · <a href="../../report.html">返回总表</a>`;
if(!segs.length){wrap.innerHTML='<div class="bad" style="padding:20px">没有可绘制的 L0 数据</div>';return}const presets=[50,100,250,500,1000,1500,3000].filter(n=>n<=segs.length),defaultN=presets.includes(250)?250:(presets.at(-1)||segs.length),rangeBox=document.getElementById('rangeBtns');presets.forEach(n=>{const b=document.createElement('button');b.dataset.range=n;b.textContent=n;if(n===defaultN)b.className='active';rangeBox.appendChild(b)});let viewA=Math.max(0,segs.length-defaultN),viewB=segs.length-1,dragging=false,dragX=0,dragA=0,dragB=0,hoverPos=null;const margin={l:72,r:22,t:22,b:42},mag=Math.max(...segs.flatMap(s=>[Math.abs(+s.p1||0),Math.abs(+s.p2||0)])),digits=mag<10?5:mag<100?4:mag<1000?3:2,price=v=>Number.isFinite(+v)?(+v).toLocaleString('en-US',{minimumFractionDigits:digits,maximumFractionDigits:digits}):'—';
const posRange=(a,b)=>[idxPos.get(+a),idxPos.get(+b)],walkFor=idx=>walks.find(w=>+w.start_seg_idx<=idx&&+w.end_seg_idx>=idx);function values(){const v=[];for(let i=viewA;i<=viewB;i++){const s=segs[i];v.push(+s.p1,+s.p2,+s.low,+s.high)}for(const k of ['L1','L2','L3','L4'])if(document.getElementById('show'+k).checked)for(const s of higher[k]||[]){const a=idxPos.get(+s.global_start),b=idxPos.get(+s.global_end);if(a!==undefined&&b!==undefined&&a<=viewB&&b>=viewA)v.push(+s.p1,+s.p2)}const f=v.filter(Number.isFinite);let lo=Math.min(...f),hi=Math.max(...f);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}if(lo===hi){lo--;hi++}const p=(hi-lo)*.08;return[lo-p,hi+p]}
function geom(){const r=wrap.getBoundingClientRect(),w=r.width,h=r.height,[lo,hi]=values(),span=viewB-viewA+1;return{w,h,lo,hi,pw:w-margin.l-margin.r,ph:h-margin.t-margin.b,x:p=>margin.l+(p-viewA)/Math.max(1,span)*(w-margin.l-margin.r),y:v=>margin.t+(hi-v)/(hi-lo)*(h-margin.t-margin.b)}}function line(x1,y1,x2,y2,c,w=1,d=[]){ctx.beginPath();ctx.setLineDash(d);ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.strokeStyle=c;ctx.lineWidth=w;ctx.stroke();ctx.setLineDash([])}function drawHigher(g,k,c,w,d){if(!document.getElementById('show'+k).checked)return;for(const s of higher[k]||[]){const a=idxPos.get(+s.global_start),b=idxPos.get(+s.global_end);if(a!==undefined&&b!==undefined&&a<=viewB&&b>=viewA)line(g.x(a),g.y(+s.p1),g.x(b+1),g.y(+s.p2),c,w,d)}}
function draw(){const g=geom();ctx.clearRect(0,0,g.w,g.h);ctx.font='12px "Times New Roman","KaiTi"';ctx.fillStyle='#071521';ctx.fillRect(0,0,g.w,g.h);for(let i=0;i<=6;i++){const v=g.lo+(g.hi-g.lo)*i/6,y=g.y(v);line(margin.l,y,g.w-margin.r,y,'#173047');ctx.fillStyle='#7890a8';ctx.textAlign='right';ctx.fillText(price(v),margin.l-8,y+4)}ctx.save();ctx.beginPath();ctx.rect(margin.l,margin.t,g.pw,g.ph);ctx.clip();if(document.getElementById('showCenters').checked)for(const c of centers){const ids=(c.member_global_indices||[]).map(Number).filter(x=>idxPos.has(x));if(!ids.length)continue;let a=idxPos.get(Math.min(...ids)),b=idxPos.get(Math.max(...ids));if(a>viewB||b<viewA)continue;a=Math.max(a,viewA);b=Math.min(b+1,viewB+1);const y1=g.y(+c.zg),y2=g.y(+c.zd);ctx.fillStyle='rgba(31,157,104,.16)';ctx.strokeStyle='rgba(31,157,104,.58)';ctx.fillRect(g.x(a),Math.min(y1,y2),Math.max(2,g.x(b)-g.x(a)),Math.abs(y2-y1));ctx.strokeRect(g.x(a),Math.min(y1,y2),Math.max(2,g.x(b)-g.x(a)),Math.abs(y2-y1))}if(document.getElementById('showBounds').checked)for(const w of walks){const[a,b]=posRange(w.start_seg_idx,w.end_seg_idx);if(a===undefined||b===undefined||a>viewB||b<viewA)continue;const c=w.status==='pending'?'rgba(255,209,102,.55)':w.status==='blocked'?'rgba(255,64,92,.45)':'rgba(91,184,255,.35)';line(g.x(a),margin.t,g.x(a),g.h-margin.b,c,1,[4,4]);line(g.x(b+1),margin.t,g.x(b+1),g.h-margin.b,c,1,[2,5])}if(document.getElementById('showPending').checked)for(const p of pending){const a=idxPos.get(+p.global_start),b=idxPos.get(+p.global_end);if(a!==undefined&&b!==undefined&&a<=viewB&&b>=viewA)line(g.x(a),g.y(+p.start_price),g.x(b+1),g.y(+p.end_price),p.status==='pending'?'#ffd166':'#64748b',4.2,[4,7])}if(document.getElementById('showL0').checked)for(let i=viewA;i<=viewB;i++){const s=segs[i],w=walkFor(+s.idx),dim=w&&w.status!=='formal'&&w.unit_type!=='walk';line(g.x(i),g.y(+s.p1),g.x(i+1),g.y(+s.p2),dim?'#9aa3b1':s.direction==='up'?'#34d399':'#f87171',dim?1.6:1.25,dim?[5,4]:[])}drawHigher(g,'L1','#5bb8ff',3.2,[]);drawHigher(g,'L2','#f59e0b',4,[10,5]);drawHigher(g,'L3','#e879f9',5,[14,6]);drawHigher(g,'L4','#f8fafc',6,[18,7]);if(hoverPos!==null)line(g.x(hoverPos+.5),margin.t,g.x(hoverPos+.5),g.h-margin.b,'#91a8bc',1,[3,3]);ctx.restore();ctx.fillStyle='#7890a8';ctx.textAlign='center';const ticks=Math.min(10,viewB-viewA);for(let i=0;i<=ticks;i++){const p=Math.round(viewA+(viewB-viewA)*i/Math.max(1,ticks));ctx.fillText(String(segs[p].idx),g.x(p+.5),g.h-margin.b+18)}document.getElementById('viewText').textContent=`当前 seg ${segs[viewA].idx}–${segs[viewB].idx}（${viewB-viewA+1} 根）`;table()}
function table(){const shown=walks.filter(w=>{const[a,b]=posRange(w.start_seg_idx,w.end_seg_idx);return a!==undefined&&b!==undefined&&a<=viewB&&b>=viewA});document.getElementById('rowCount').textContent=`${shown.length} 个 unit 与当前视窗相交`;document.getElementById('walkRows').innerHTML=shown.map(w=>{const core=w.forming_core_start_seg_idx!=null?`核 ${w.forming_core_start_seg_idx}–${w.forming_core_end_seg_idx}`:(w.completion_evidence||'—');return`<tr data-start="${esc(w.start_seg_idx)}" data-end="${esc(w.end_seg_idx)}"><td>${esc(w.label)}</td><td class="status-${esc(w.status)}">${esc(w.unit_type)} / ${esc(w.status)}${w.reason?`<div class="sub">${esc(w.reason)}</div>`:''}</td><td>${esc(dir(w.direction))}</td><td>${esc(w.start_seg_idx)}–${esc(w.end_seg_idx)}</td><td>${esc(w.segment_count)}</td><td>${price(w.start_price)} → ${price(w.end_price)}</td><td class="${w.projects_to_formal_l1?'ok':'bad'}">${w.projects_to_formal_l1?'是':'否'}</td><td>${esc(core)}</td></tr>`}).join('');document.querySelectorAll('#walkRows tr').forEach(tr=>tr.onclick=()=>focus(+tr.dataset.start,+tr.dataset.end))}
function setRange(n){n=Math.min(n,segs.length);viewB=segs.length-1;viewA=Math.max(0,viewB-n+1);hoverPos=null;tip.style.display='none';document.querySelectorAll('[data-range]').forEach(b=>b.classList.toggle('active',+b.dataset.range===n));draw()}function focus(ai,bi){const a=idxPos.get(ai),b=idxPos.get(bi);if(a===undefined||b===undefined)return;const p=Math.max(2,Math.ceil((b-a+1)*.18));viewA=Math.max(0,a-p);viewB=Math.min(segs.length-1,b+p);draw();wrap.scrollIntoView({behavior:'smooth',block:'center'})}document.querySelectorAll('[data-range]').forEach(b=>b.onclick=()=>setRange(+b.dataset.range));document.getElementById('allBtn').onclick=()=>setRange(segs.length);for(const id of ['showL0','showL1','showL2','showL3','showL4','showCenters','showPending','showBounds'])document.getElementById(id).onchange=draw;
canvas.addEventListener('wheel',e=>{e.preventDefault();const g=geom(),r=canvas.getBoundingClientRect(),old=viewB-viewA+1,p=Math.max(viewA,Math.min(viewB+1,viewA+(e.clientX-r.left-margin.l)/Math.max(1,g.pw)*old)),n=Math.max(10,Math.min(segs.length,Math.round(old*(e.deltaY<0?.78:1.28)))),ratio=(p-viewA)/old;let a=Math.round(p-ratio*n);a=Math.max(0,Math.min(segs.length-n,a));viewA=a;viewB=a+n-1;draw()},{passive:false});canvas.addEventListener('pointerdown',e=>{dragging=true;dragX=e.clientX;dragA=viewA;dragB=viewB;canvas.setPointerCapture(e.pointerId)});canvas.addEventListener('pointerup',e=>{dragging=false;canvas.releasePointerCapture(e.pointerId)});canvas.addEventListener('pointerleave',()=>{if(!dragging){hoverPos=null;tip.style.display='none';draw()}});canvas.addEventListener('pointermove',e=>{const g=geom(),r=canvas.getBoundingClientRect();if(dragging){const dp=Math.round((dragX-e.clientX)/Math.max(1,g.pw)*(dragB-dragA+1)),span=dragB-dragA;viewA=Math.max(0,Math.min(segs.length-1-span,dragA+dp));viewB=viewA+span;draw();return}const p=Math.max(viewA,Math.min(viewB,Math.floor(viewA+(e.clientX-r.left-margin.l)/Math.max(1,g.pw)*(viewB-viewA+1)))),s=segs[p],w=walkFor(+s.idx);hoverPos=p;tip.style.display='block';tip.style.left=Math.min(r.width-275,Math.max(8,e.clientX-r.left+13))+'px';tip.style.top=Math.min(r.height-120,Math.max(8,e.clientY-r.top+13))+'px';tip.innerHTML=`<b>L0 seg ${esc(s.idx)}</b>　${esc(dir(s.direction))}<br>${esc(s.t1)} → ${esc(s.t2)}<br>价格 ${price(s.p1)} → ${price(s.p2)}<br>确认：${s.is_sure?'是':'否'}　单元：${w?`${esc(w.start_seg_idx)}–${esc(w.end_seg_idx)} / ${esc(w.status)}`:'—'}`;draw()});function resize(){const dpr=Math.max(1,devicePixelRatio||1),r=wrap.getBoundingClientRect();canvas.width=Math.round(r.width*dpr);canvas.height=Math.round(r.height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);draw()}new ResizeObserver(resize).observe(wrap);resize()})();
</script></body></html>'''.replace("__PAYLOAD__", payload)


def _display_count(mapping: Mapping[str, Any], level: str) -> str:
    value = mapping.get(level)
    return "—" if value is None else escape(str(value))


def render_index_html(batch: Mapping[str, Any]) -> str:
    """Render the V22 batch index, including incomplete/failed rows safely."""
    results = list(batch.get("results") or [])
    ready = sum(1 for row in results if row.get("status") == "ready")
    blocked = sum(1 for row in results if row.get("status") == "blocked_by_contract")
    failed = sum(1 for row in results if row.get("status") == "failed")
    title = str(batch.get("report_title") or "V22 · 全历史 L0→L4 划分")
    blurb = str(
        batch.get("report_blurb")
        or "使用保存的全历史 L0 输入按 V22 规则递归到 L4；未发布 MT5 文件。"
    )
    out_rel = str(batch.get("output_relpath") or "var/v22_full_18/")
    rows_html: list[str] = []
    for row in results:
        symbol = str(row.get("symbol") or row.get("stub") or "未知品种")
        stub = str(row.get("stub") or "")
        status = str(row.get("status") or "failed")
        klass = "ok" if status == "ready" else "bad"
        label = {
            "ready": "通过",
            "blocked_by_contract": "结构阻断",
            "failed": "失败",
        }.get(status, status)
        levels = row.get("level_counts") or row.get("segments") or {}
        centers = row.get("center_counts") or row.get("centers") or {}
        forming = row.get("forming") or []
        forming_text = "<br>".join(
            escape(f"{item.get('level', '—')} {(item.get('range') or ['—', '—'])[0]}–{(item.get('range') or ['—', '—'])[1]}")
            for item in forming
            if isinstance(item, Mapping)
        ) or "—"
        detail = ""
        if status == "blocked_by_contract":
            issues = [str(item) for item in row.get("contract_errors") or []]
            detail = "；".join(issues[:5]) or "契约未通过"
        elif status == "failed":
            detail = str(row.get("error") or "未记录错误详情")
        reason = f"<br><span class='small'>{escape(detail)}</span>" if detail else ""
        input_count = row.get("input_count")
        input_text = "—" if input_count is None else escape(str(input_count))
        if stub:
            links = (
                f"<a href='evidence/{escape(stub)}/partition.html'>划分图</a> · "
                f"<a href='evidence/{escape(stub)}/combined.html'>L0–L4 SVG</a> · "
                f"<a href='evidence/{escape(stub)}/result.json'>结果</a> · "
                f"<a href='evidence/{escape(stub)}/input.json'>输入</a>"
            )
        else:
            links = "—"
        rows_html.append(
            f"<tr><td>{escape(symbol)}</td><td class='{klass}'>V22 {escape(label)}{reason}</td>"
            f"<td>{' / '.join(_display_count(levels, level) for level in ('L0','L1','L2','L3','L4'))}</td>"
            f"<td>{' / '.join(_display_count(centers, level) for level in ('L0','L1','L2','L3','L4'))}</td>"
            f"<td>{forming_text}</td><td>{escape(str(row.get('elapsed_seconds') if row.get('elapsed_seconds') is not None else '—'))}</td>"
            f"<td>{input_text} 段<br>{links}</td></tr>"
        )
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{escape(title)}</title>
<style>body{{max-width:1600px;margin:28px auto;padding:0 22px;background:#f8f7f2;color:#243746;font:18px/1.6 "Times New Roman","KaiTi","STKaiti","楷体",serif}}h1{{font-size:30px}}table{{width:100%;border-collapse:collapse;background:white}}td,th{{padding:10px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}}th{{background:#eaf0f2}}.ok{{color:#17633b}}.bad{{color:#ad352e}}a{{color:#2269a1}}.small{{font-size:15px}}</style>
<h1>{escape(title)}</h1><p><b>{ready} 个通过结构校验；{blocked} 个被结构质量门阻断；{failed} 个失败。</b><br>{blurb}</p>
<p>计算 {escape(str(batch.get('elapsed_seconds') if batch.get('elapsed_seconds') is not None else '—'))} 秒。规则指纹：<span class="small">{escape(str(batch.get('algorithm_revision') or '—'))}</span></p>
<table><tr><th>品种</th><th>状态</th><th>L0 / L1 / L2 / L3 / L4 线段</th><th>L0 / L1 / L2 / L3 / L4 中枢</th><th>生成中范围</th><th>秒</th><th>输入及图</th></tr>{''.join(rows_html)}</table>
<p class="small">规则版本：{escape(str(batch.get('rule_version') or '—'))}。文件写在 <code>{escape(out_rel)}</code>。</p></html>'''


__all__ = ["chart_payload", "compact_ranges", "render_index_html", "render_symbol_html", "summarize_levels"]
