from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Build a visual, fail-closed review page for the latest L0 window.

The page is deliberately an audit artifact, not a trading signal.  It uses the
official L0-L4 delivery bundle and the official BSP builder, then keeps only
events whose target level is L1.  Every L0-L4 segment remains visible so a
reviewer can inspect the recursive geometry while the chart labels only L1
BSP events.
"""

import argparse
import hashlib
import html
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


REPO_ROOT = Path(__file__).resolve().parents[1]
from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths  # noqa: E402
add_project_paths()
from _paths import VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402
add_project_paths()
for source in (CORE_ROOT / "src", VER5_SRC, Path(__file__).resolve().parent):
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))

from mt5_sync_support.higher_level import (  # noqa: E402
    build_l0_to_l4_delivery,
    build_sidepath_signal_payloads,
    validate_l0_to_l4_sidepath_bundle,
)
from generate_l1_bsp_signal_review_html import (  # noqa: E402
    LEVELS,
    _event_payload,
    _rows,
    _segment_payload,
)


DEFAULT_LIMIT = 500
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
VALID_BSP_CODES = frozenset({"1B", "1S", "2B", "2S", "3B", "3S"})


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _normalize_raw_l0(raw_payload: Any) -> list[dict[str, Any]]:
    """Assign stable source-order indices without changing the source file.

    MT5 sync L0 files currently contain ``name/t1/p1/t2/p2/color/is_sure`` and
    no index.  The official adapter intentionally creates level-local indices,
    so this pre-normalization retains the source-order index as provenance for
    the selected window and prevents a made-up segment name from being used as
    identity.
    """
    rows = _rows(raw_payload, "segments")
    normalized: list[dict[str, Any]] = []
    for source_order, source in enumerate(rows):
        row = dict(source)
        # The repository's root-L0 provenance is zero-based.  Higher-level
        # segment ``idx`` values remain level-local (the official adapter uses
        # 1-based local indices), but source roots must stay comparable across
        # snapshots and across the existing MT5 artifacts.
        row["idx"] = source_order
        row["source_original_idx"] = source_order
        row["source_original_name"] = str(source.get("name") or "")
        normalized.append(row)
    return normalized


def _continuity_gaps(rows: Sequence[Mapping[str, Any]]) -> int:
    gaps = 0
    for previous, current in zip(rows, rows[1:]):
        if str(previous.get("t2") or "") != str(current.get("t1") or ""):
            gaps += 1
    return gaps


def build_l1_review_payload(
    bundle: Mapping[str, Any],
    bsp: Mapping[str, Any],
    *,
    input_l0_count: int,
    source_global_root_range: Sequence[int],
    source_l0_sha256: str = "",
    klines_sha256: str = "",
    raw_l0_path: str = "",
    klines_path: str = "",
    full_raw_l0_count: int | None = None,
    selected_time_range: Sequence[str] = (),
    latest_kline_time: str = "",
    latest_kline_close: Any = None,
    selected_tail_is_sure: bool | None = None,
    continuity_gaps: int = 0,
    contract_validation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create the compact JSON consumed by the SVG page.

    Filtering is performed here, before HTML generation, so a non-L1 event
    cannot accidentally become a marker through a future front-end change.
    """
    raw_levels = bundle.get("levels") or {}
    levels: dict[str, list[dict[str, Any]]] = {}
    all_roots: list[int] = []
    for level in LEVELS:
        compact = [
            item
            for row in _rows(raw_levels.get(level))
            if (item := _segment_payload(row)) is not None
        ]
        levels[level] = compact
        for row in compact:
            all_roots.extend((int(row["root_start"]), int(row["root_end"])))
    if not all_roots:
        raise ValueError("official bundle has no root-L0 provenance")

    l0_by_idx = {
        int(row["idx"]): row
        for row in levels["L0"]
        if row.get("idx") is not None
    }
    l1_by_idx = {
        int(row["idx"]): row
        for row in levels["L1"]
        if row.get("idx") is not None
    }
    raw_events = _rows(bsp, "events")
    filtered_raw_events = [
        event
        for event in raw_events
        if str(event.get("target_level") or "") == "L1"
        and str(event.get("bsp_code") or "") in VALID_BSP_CODES
    ]
    events = [
        item
        for raw_event in filtered_raw_events
        if (
            item := _event_payload(
                raw_event,
                l0_by_idx=l0_by_idx,
                l1_by_idx=l1_by_idx,
                l0_rows=levels["L0"],
            )
        ) is not None
    ]
    events.sort(key=lambda event: (int(event["marker_root"]), str(event["event_id"])))
    confirmed = [event for event in events if event["confirmed"]]
    root_min, root_max = min(all_roots), max(all_roots)
    state_counts = Counter(str(event.get("state") or "") for event in events)
    family_counts = Counter(str(event.get("family") or "") for event in events)
    code_counts = Counter(str(event.get("bsp_code") or "") for event in events)
    manifest = dict(bundle.get("manifest") or {})
    return {
        "schema_version": "xauusd_recent_500_l0_l1_bsp_review_v1",
        "symbol": str(bundle.get("symbol") or SYMBOL),
        "base_level": str(bundle.get("base_level") or BASE_LEVEL),
        "only_target_level": "L1",
        "default_window_count": int(input_l0_count),
        "input_l0_count": int(input_l0_count),
        "source_global_root_range": [int(value) for value in source_global_root_range],
        "full_raw_l0_count": int(full_raw_l0_count or input_l0_count),
        "selected_time_range": [str(value) for value in selected_time_range],
        "continuity_gap_count": int(continuity_gaps),
        "selected_tail_is_sure": selected_tail_is_sure,
        "latest_kline_time": str(latest_kline_time or ""),
        "latest_kline_close": _float_or_none(latest_kline_close),
        "source": {
            "raw_l0_path": str(raw_l0_path),
            "raw_l0_sha256": str(source_l0_sha256),
            "klines_path": str(klines_path),
            "klines_sha256": str(klines_sha256),
            "bundle_schema_version": str(bundle.get("schema_version") or ""),
            "manifest_revision": str(manifest.get("revision") or ""),
            "algorithm_revision": str(manifest.get("algorithm_revision") or ""),
        },
        "contract_validation": dict(contract_validation or {}),
        "official_bundle_generated_at": str(bundle.get("generated_at") or ""),
        "root_min": int(root_min),
        "root_max": int(root_max),
        "root_count": int(root_max - root_min + 1),
        "levels": levels,
        "level_counts": {level: len(levels[level]) for level in LEVELS},
        "events": events,
        "event_count": len(events),
        "confirmed_event_count": len(confirmed),
        "candidate_event_count": len(events) - len(confirmed),
        "filtered_out_event_count": len(raw_events) - len(filtered_raw_events),
        "state_counts": dict(state_counts),
        "family_counts": dict(family_counts),
        "code_counts": dict(code_counts),
        "triggered_count": 0,
        "historical_snapshot_only": True,
        "semantic_mapping_status": "engineering_only",
        "bsp_rules_revision": next(
            (
                str(dict(event.get("revisions") or {}).get("bsp_rules_revision") or "")
                for event in raw_events
                if dict(event.get("revisions") or {}).get("bsp_rules_revision")
            ),
            "",
        ),
    }


def _event_table(events: Sequence[Mapping[str, Any]]) -> str:
    if not events:
        return "<tr><td colspan='8'>最近500个L0窗口内没有L1 BSP事件</td></tr>"
    rows: list[str] = []
    for event in events:
        code = html.escape(str(event.get("bsp_code") or ""))
        side_class = "buy" if event.get("side") == "buy" else "sell"
        status = "历史确认" if event.get("confirmed") else "结构候选"
        rows.append(
            "<tr>"
            f"<td><b class='{side_class}'>{code}</b></td>"
            f"<td>{html.escape(str(event.get('state') or ''))}<br>{status}</td>"
            f"<td>{html.escape(str(event.get('structure_time') or ''))}</td>"
            f"<td>{float(event.get('event_price') or 0.0):.2f}</td>"
            f"<td>{html.escape(str(event.get('confirmation_time') or '')) or '—'}</td>"
            f"<td>{event.get('root_start')}-{event.get('root_end')} / marker {event.get('marker_root')}</td>"
            f"<td><select class='verdict' data-event-id='{html.escape(str(event.get('event_id') or ''), quote=True)}'>"
            "<option value=''>待审核</option><option value='match'>符合</option>"
            "<option value='wrong_type'>类型错误</option><option value='false_positive'>误报</option>"
            "<option value='wrong_time'>时点错误</option>"
            "<option value='future_function'>未来函数</option>"
            "<option value='uncertain'>不确定</option></select></td>"
            "<td><textarea class='note' rows='2' placeholder='人工判断依据'></textarea></td>"
            "</tr>"
        )
    return "".join(rows)


def build_l1_review_html(payload: Mapping[str, Any]) -> str:
    """Render a self-contained SVG chart and L1-only review table."""
    embedded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    events = list(payload.get("events") or [])
    counts = dict(payload.get("level_counts") or {})
    source = dict(payload.get("source") or {})
    validation = dict(payload.get("contract_validation") or {})
    validation_text = "通过" if validation.get("passed") is True else "未通过/未提供"
    source_range = payload.get("source_global_root_range") or []
    time_range = payload.get("selected_time_range") or []
    status_note = (
        "当前窗口没有L1 BSP事件。"
        if not events
        else f"当前窗口检测到 {len(events)} 个L1 BSP事件；候选不会被解释为实时可执行信号。"
    )
    metric_cards = "".join(
        f"<div class='metric'><span>{level}</span><b>{int(counts.get(level, 0))}</b></div>"
        for level in LEVELS
    )
    metric_cards += (
        f"<div class='metric'><span>L1 BSP</span><b>{len(events)}</b></div>"
        f"<div class='metric'><span>历史确认</span><b>{int(payload.get('confirmed_event_count') or 0)}</b></div>"
        f"<div class='metric'><span>结构候选</span><b>{int(payload.get('candidate_event_count') or 0)}</b></div>"
    )
    template = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__SYMBOL__ __BASE_LEVEL__ 最近500个L0线段 / 仅L1买卖点人工复核</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#20374e;--text:#e8f0f8;--muted:#8da4b9;--buy:#39d98a;--sell:#ff6476;--gold:#ffd166;--blue:#5bb8ff;--purple:#b790ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 "Microsoft YaHei","Segoe UI",sans-serif}.wrap{max-width:1650px;margin:auto;padding:22px}h1{margin:0;font-size:27px}h2{margin:0 0 10px;font-size:18px}.sub{color:var(--muted);margin:5px 0 14px}.banner{padding:13px 16px;border:1px solid #795d20;background:#2c2614;border-radius:10px;color:#ffe5a1}.banner b{color:#fff}.metrics{display:grid;grid-template-columns:repeat(8,minmax(90px,1fr));gap:8px;margin:12px 0}.metric,.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px}.metric{padding:10px 12px}.metric span{color:var(--muted);font-size:12px;display:block}.metric b{font-size:20px}.panel{padding:14px;margin:12px 0}.toolbar{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:9px}.toolbar button,.toggle,.review-actions button{border:1px solid #294963;background:#102338;color:#dceafa;padding:7px 10px;border-radius:8px;cursor:pointer}.toolbar button.active{border-color:var(--buy);color:#76edb5}.toggle input{vertical-align:-2px}#chart{display:block;width:100%;height:auto;background:#071521;border-radius:8px}.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin-top:8px}.swatch{display:inline-block;width:17px;height:4px;margin-right:5px;vertical-align:3px}.buy{color:var(--buy)}.sell{color:var(--sell)}.info-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.fact{background:#091724;border-left:3px solid var(--blue);padding:9px 11px;margin:7px 0}.warn{border-left-color:var(--gold)}.mono,code{font:12px/1.5 Consolas,monospace;color:#9bb0c3;word-break:break-all}code{color:#82d3ff}table{width:100%;border-collapse:collapse}th,td{padding:8px;border-bottom:1px solid #20374e;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:500}.table-scroll{overflow:auto}select,textarea{width:100%;min-width:110px;border:1px solid #294963;background:#091724;color:#e8f0f8;padding:6px;border-radius:6px}.review-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0}.ok{color:var(--buy)}.bad{color:var(--sell)}@media(max-width:1050px){.metrics{grid-template-columns:repeat(4,1fr)}.info-grid{grid-template-columns:1fr}}@media(max-width:650px){.wrap{padding:10px}.metrics{grid-template-columns:repeat(2,1fr)}}
</style></head><body><main class="wrap">
<h1>__SYMBOL__ __BASE_LEVEL__ 最近500个L0线段：只标注L1买卖点</h1>
<div class="sub">输入是官方MT5 L0段的尾部500段；图中绘制官方 L0-L4 线段，正式买卖点严格过滤为 <code>target_level=L1</code>。；不接EA，不输出自动交易信号。</div>
<div class="banner"><b>审查口径：</b>__STATUS_NOTE__ 这是最终快照的结构审查材料；结构候选/历史确认都不能倒推为当时已触发的实时信号。中枢与走势类型的原文等价映射仍标记为 <code>engineering_only</code>。</div>
<section class="metrics">__METRIC_CARDS__</section>
    <section class="panel"><div class="toolbar"><button data-window="500" class="active">最近500（默认）</button><button data-window="250">最近250</button><button data-window="all">全窗口</button><span class="toggle"><input type="checkbox" data-level="L0" checked> L0</span><span class="toggle"><input type="checkbox" data-level="L1" checked> L1</span><span class="toggle"><input type="checkbox" data-level="L2"> L2</span><span class="toggle"><input type="checkbox" data-level="L3"> L3</span><span class="toggle"><input type="checkbox" data-level="L4"> L4</span></div>
<svg id="chart" viewBox="0 0 1580 820" role="img" aria-label="官方L0到L4线段与L1买卖点"></svg>
<div class="legend"><span><i class="swatch" style="background:#748ba1"></i>L0</span><span><i class="swatch" style="background:#5bb8ff"></i>L1</span><span><i class="swatch" style="background:#ffd166"></i>L2</span><span><i class="swatch" style="background:#b790ff"></i>L3</span><span><i class="swatch" style="background:#48d597"></i>L4</span><span>圆点=结构极值；三角=末端L0内部确认；文字标签=正式L1 BSP</span></div></section>
<section class="info-grid"><div class="panel"><h2>输入与合同</h2><div class="fact">原始L0总数 <code>__FULL_COUNT__</code>；本次使用 <code>__INPUT_COUNT__</code> 段；源序号 <code>__SOURCE_RANGE__</code>。</div><div class="fact">时间范围 <code>__TIME_RANGE__</code>；最新K线 <code>__LATEST_TIME__</code> / close <code>__LATEST_CLOSE__</code>。</div><div class="fact">官方L0-L4合同：<b class="__VALIDATION_CLASS__">__VALIDATION__</b>；连续端点缺口 <code>__GAPS__</code>。</div><div class="fact warn">尾段 is_sure=<code>__TAIL_SURE__</code>。若为 false，尾部结构允许下一快照移动或消失，不能确认正式点。</div><div class="mono">raw L0 sha256: __L0_SHA__<br>klines sha256: __KLINES_SHA__</div></div><div class="panel"><h2>机器结果</h2><div class="fact">L1 BSP：<code>__EVENT_COUNT__</code>；历史确认：<code>__CONFIRMED_COUNT__</code>；结构候选：<code>__CANDIDATE_COUNT__</code>；当前TRIGGERED：<code>0</code>。</div><div class="fact">BSP代码分布：<code>__CODE_COUNTS__</code></div><div class="fact">状态分布：<code>__STATE_COUNTS__</code></div><div class="fact warn">页面只提供人工核对定位；确认“符合/类型错误/误报/不确定”后可导出本地审核JSON。</div></div></section>
    <section class="panel"><h2>仅 L1 BSP 事件（人工审核）</h2><div class="review-actions"><label>审核人 <input id="reviewer" style="width:180px" placeholder="姓名/代号"></label><button id="save">保存浏览器草稿</button><button id="export">导出审核JSON</button><span id="progress" class="bad">尚未完成审核</span></div><div class="table-scroll"><table><thead><tr><th>代码</th><th>状态</th><th>结构时间</th><th>结构价</th><th>L0确认时间</th><th>root / marker</th><th>人工结论</th><th>依据</th></tr></thead><tbody>__EVENT_TABLE__</tbody></table></div></section>
    <section class="panel"><h2>人工漏报记录</h2><div class="fact warn">如果图上存在你认为成立但程序没有标出的 L1 买卖点，请逐行填写：时间、价格、类型（1B/1S/2B/2S/3B/3S）和判断依据。</div><textarea id="missed-points" rows="6" placeholder="例如：2026-07-14 03:07，3983.13；理由：……"></textarea><div class="fact">导出JSON后运行 <code>python scripts\analyze_recent_500_l1_manual_review.py &lt;审核JSON&gt; --output &lt;分析JSON&gt;</code>，计算正式点的误报、漏报、时点错误和未来函数统计。</div></section>
<section class="panel"><details><summary>展开页面JSON（含官方L0-L4线段及L1事件）</summary><pre class="mono">__PAYLOAD_PRETTY__</pre></details></section>
</main><script id="payload" type="application/json">__PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('payload').textContent),svg=document.getElementById('chart'),NS='http://www.w3.org/2000/svg';
const colors={L0:'#748ba1',L1:'#5bb8ff',L2:'#ffd166',L3:'#b790ff',L4:'#48d597'},widths={L0:1.2,L1:2.6,L2:3.8,L3:5.2,L4:7},opacity={L0:.35,L1:.9,L2:.72,L3:.6,L4:.48};
    const visible={L0:true,L1:true,L2:false,L3:false,L4:false};let windowCount=500,windowEnd=data.root_max;
function el(tag,attrs={},text=''){const n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(text)n.textContent=text;return n}
function clamp(v,a,b){return Math.max(a,Math.min(b,v))}
function render(){svg.replaceChildren();const W=1580,H=820,L=82,R=28,T=34,B=62,count=Math.min(windowCount,data.root_max-data.root_min+1),xmax=clamp(windowEnd,data.root_min+count-1,data.root_max),xmin=Math.max(data.root_min,xmax-count+1);const rows=[];for(const lv of ['L4','L3','L2','L1','L0'])if(visible[lv])for(const s of data.levels[lv]||[])if(Number(s.root_end)>=xmin&&Number(s.root_start)<=xmax)rows.push([lv,s]);const prices=[];for(const [,s] of rows)for(const v of [s.p1,s.p2,s.low,s.high])if(Number.isFinite(Number(v)))prices.push(Number(v));for(const e of data.events||[])if(e.marker_root>=xmin&&e.marker_root<=xmax)for(const v of [e.event_price,e.confirmation_price])if(Number.isFinite(Number(v)))prices.push(Number(v));if(!prices.length){svg.append(el('text',{x:100,y:200,fill:'#e8f0f8','font-size':20},'无可绘制的官方线段'));return}let ymin=Math.min(...prices),ymax=Math.max(...prices),pad=(ymax-ymin)*.08||1;ymin-=pad;ymax+=pad;const x=r=>L+(r-xmin)/(Math.max(1,xmax-xmin+1))*(W-L-R),y=p=>T+(ymax-p)/(ymax-ymin)*(H-T-B);svg.append(el('rect',{x:0,y:0,width:W,height:H,fill:'#071521'}));for(let i=0;i<=7;i++){const p=ymin+(ymax-ymin)*i/7,yy=y(p);svg.append(el('line',{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#173047'}));svg.append(el('text',{x:8,y:yy+4,fill:'#7890a8','font-size':11},p.toFixed(2)))}for(let i=0;i<=10;i++){const root=Math.round(xmin+(xmax-xmin)*i/10),xx=x(root);svg.append(el('line',{x1:xx,y1:T,x2:xx,y2:H-B,stroke:'#102b40'}));svg.append(el('text',{x:xx-22,y:H-28,fill:'#7890a8','font-size':11},String(root)))}for(const [lv,s] of rows){const line=el('line',{x1:x(Number(s.root_start)),y1:y(Number(s.p1)),x2:x(Number(s.root_end)+1),y2:y(Number(s.p2)),stroke:colors[lv],'stroke-width':widths[lv],opacity:opacity[lv],'stroke-linecap':'round'});const title=el('title',{},`${lv} ${s.name||s.idx} | ${s.t1} -> ${s.t2} | root ${s.root_start}-${s.root_end}`);line.append(title);svg.append(line)}const events=(data.events||[]).filter(e=>Number(e.marker_root)>=xmin&&Number(e.marker_root)<=xmax);for(let i=0;i<events.length;i++){const e=events[i],buy=e.side==='buy',cx=x(Number(e.marker_root)+.5),cy=y(Number(e.confirmed?e.confirmation_price:e.event_price)),ax=x(Number(e.anchor_root)+.5),ay=y(Number(e.event_price));svg.append(el('line',{x1:ax,y1:ay,x2:cx,y2:cy,stroke:buy?'#39d98a':'#ff6476','stroke-width':1.2,'stroke-dasharray':'4 4',opacity:.9}));svg.append(el('circle',{cx:ax,cy:ay,r:6,fill:'#071521',stroke:buy?'#39d98a':'#ff6476','stroke-width':2}));if(e.confirmed){const d=buy?`M ${cx} ${cy-10} L ${cx+10} ${cy+8} L ${cx-10} ${cy+8} Z`:`M ${cx} ${cy+10} L ${cx+10} ${cy-8} L ${cx-10} ${cy-8} Z`;svg.append(el('path',{d,fill:buy?'#39d98a':'#ff6476',stroke:'#fff','stroke-width':1.5}))}else svg.append(el('circle',{cx,cy,r:6,fill:buy?'#39d98a':'#ff6476',stroke:'#fff','stroke-width':1.5}));const bw=315,bh=73,preferRight=cx<W*.72,bx=clamp(preferRight?cx+16:cx-bw-16,L+2,W-R-bw-2),by=clamp((i%2===0?cy-92:cy+18),T+2,H-B-bh-2),edgeX=preferRight?bx:bx+bw,edgeY=by+bh/2;svg.append(el('line',{x1:cx,y1:cy,x2:edgeX,y2:edgeY,stroke:buy?'#39d98a':'#ff6476','stroke-width':1.2}));svg.append(el('rect',{x:bx,y:by,width:bw,height:bh,rx:8,fill:'#0b1c2a',stroke:buy?'#39d98a':'#ff6476','stroke-width':1.7,opacity:.98}));svg.append(el('text',{x:bx+10,y:by+19,fill:buy?'#5be8a3':'#ff8492','font-size':15,'font-weight':700},`${e.bsp_code} · L1 · ${e.confirmed?'历史确认':'结构候选'}`));svg.append(el('text',{x:bx+10,y:by+39,fill:'#e7f0f8','font-size':12},`${e.structure_time}  price ${Number(e.event_price).toFixed(2)}`));svg.append(el('text',{x:bx+10,y:by+58,fill:'#a9bece','font-size':11},`root ${e.root_start}-${e.root_end} · marker ${e.marker_root}`))}svg.append(el('text',{x:L,y:19,fill:'#91a8bc','font-size':12},`显示root ${xmin}-${xmax} · 官方线段 ${rows.length} · 仅L1 BSP ${events.length}`))}
document.querySelectorAll('[data-window]').forEach(button=>button.onclick=()=>{windowCount=button.dataset.window==='all'?data.root_max-data.root_min+1:Number(button.dataset.window);windowEnd=data.root_max;document.querySelectorAll('[data-window]').forEach(x=>x.classList.toggle('active',x===button));render()});document.querySelectorAll('[data-level]').forEach(box=>box.onchange=()=>{visible[box.dataset.level]=box.checked;render()});
    const storageKey=`recent500-l1-review:${data.symbol}:${data.base_level}:${data.root_max}`;function collect(){const verdicts=[...document.querySelectorAll('.verdict')].map(x=>({event_id:x.dataset.eventId,verdict:x.value,note:x.closest('tr')?.querySelector('.note')?.value||''}));return {schema_version:'recent500_l1_manual_review_v2',reviewer:document.getElementById('reviewer').value.trim(),reviewed_at:new Date().toISOString(),source:{symbol:data.symbol,base_level:data.base_level,root_max:data.root_max,events:data.events.map(e=>`${e.event_id}:${e.event_revision||''}`)},verdicts,missed_points_raw:document.getElementById('missed-points').value.trim()}}function update(){const r=collect(),pending=r.verdicts.filter(x=>!x.verdict).length,done=r.verdicts.length>0&&pending===0;document.getElementById('progress').textContent=done?'已为所有正式点填写结论':`待审核 ${pending}/${r.verdicts.length}`;document.getElementById('progress').className=done?'ok':'bad'}function restore(){let saved;try{saved=JSON.parse(localStorage.getItem(storageKey)||'null')}catch(_){saved=null}if(!saved)return;document.getElementById('reviewer').value=saved.reviewer||'';document.getElementById('missed-points').value=saved.missed_points_raw||'';for(const row of saved.verdicts||[]){const x=[...document.querySelectorAll('.verdict')].find(v=>v.dataset.eventId===row.event_id);if(x){x.value=row.verdict||'';const note=x.closest('tr')?.querySelector('.note');if(note)note.value=row.note||''}}}function save(){localStorage.setItem(storageKey,JSON.stringify(collect()));update()}function exportReview(){const blob=new Blob([JSON.stringify(collect(),null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${data.symbol}_${data.base_level}_recent500_L1_review.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}document.getElementById('save').onclick=save;document.getElementById('export').onclick=exportReview;document.querySelectorAll('.verdict,.note,#reviewer,#missed-points').forEach(x=>x.addEventListener('change',update));render();restore();update();
</script></body></html>'''
    replacements = {
        "__SYMBOL__": html.escape(str(payload.get("symbol") or SYMBOL)),
        "__BASE_LEVEL__": html.escape(str(payload.get("base_level") or BASE_LEVEL)),
        "__STATUS_NOTE__": html.escape(status_note),
        "__METRIC_CARDS__": metric_cards,
        "__FULL_COUNT__": int(payload.get("full_raw_l0_count") or 0),
        "__INPUT_COUNT__": int(payload.get("input_l0_count") or 0),
        "__SOURCE_RANGE__": html.escape("-".join(str(value) for value in source_range)),
        "__TIME_RANGE__": html.escape(" → ".join(str(value) for value in time_range)),
        "__LATEST_TIME__": html.escape(str(payload.get("latest_kline_time") or "")),
        "__LATEST_CLOSE__": html.escape(str(payload.get("latest_kline_close") or "")),
        "__VALIDATION__": validation_text,
        "__VALIDATION_CLASS__": "ok" if validation.get("passed") is True else "bad",
        "__GAPS__": int(payload.get("continuity_gap_count") or 0),
        "__TAIL_SURE__": str(payload.get("selected_tail_is_sure")).lower(),
        "__L0_SHA__": html.escape(str(source.get("raw_l0_sha256") or "")),
        "__KLINES_SHA__": html.escape(str(source.get("klines_sha256") or "")),
        "__EVENT_COUNT__": len(events),
        "__CONFIRMED_COUNT__": int(payload.get("confirmed_event_count") or 0),
        "__CANDIDATE_COUNT__": int(payload.get("candidate_event_count") or 0),
        "__CODE_COUNTS__": html.escape(json.dumps(payload.get("code_counts") or {}, ensure_ascii=False)),
        "__STATE_COUNTS__": html.escape(json.dumps(payload.get("state_counts") or {}, ensure_ascii=False)),
        "__EVENT_TABLE__": _event_table(events),
        "__PAYLOAD__": embedded,
        "__PAYLOAD_PRETTY__": html.escape(json.dumps(payload, ensure_ascii=False, indent=2)),
    }
    for key, value in replacements.items():
        template = template.replace(key, str(value))
    return template


def analyze(
    raw_l0_path: Path,
    klines_path: Path,
    *,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    if limit <= 0:
        raise ValueError("limit must be positive")
    raw_payload = json.loads(raw_l0_path.read_text(encoding="utf-8-sig"))
    all_rows = _normalize_raw_l0(raw_payload)
    if len(all_rows) < limit:
        raise ValueError(f"raw L0 contains only {len(all_rows)} segments, requested {limit}")
    selected = all_rows[-limit:]
    source_range = [int(selected[0]["idx"]), int(selected[-1]["idx"])]
    kline_payload = json.loads(klines_path.read_text(encoding="utf-8-sig"))
    klines = _rows(kline_payload, "rows")
    bundle = build_l0_to_l4_delivery(selected, symbol=SYMBOL, base_level=BASE_LEVEL)
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    if validation.get("passed") is not True:
        raise RuntimeError(f"official L0-L4 validation failed: {validation.get('errors')}")
    signals = build_sidepath_signal_payloads(
        bundle,
        symbol=SYMBOL,
        base_level=BASE_LEVEL,
        klines=klines,
        first_class_anchor_ledger=[],
    )
    if signals.get("signal_status") != "ok":
        raise RuntimeError(f"official BSP analysis failed: {signals.get('signal_failures')}")
    bsp = dict(signals.get("bsp_events") or {})
    if bsp.get("status") != "ok":
        raise RuntimeError(f"official BSP payload unavailable: {bsp.get('reason')}")
    payload = build_l1_review_payload(
        bundle,
        bsp,
        input_l0_count=limit,
        source_global_root_range=source_range,
        source_l0_sha256=_sha256(raw_l0_path),
        klines_sha256=_sha256(klines_path),
        raw_l0_path=str(raw_l0_path),
        klines_path=str(klines_path),
        full_raw_l0_count=len(all_rows),
        selected_time_range=[str(selected[0].get("t1") or ""), str(selected[-1].get("t2") or "")],
        latest_kline_time=str((klines[-1] if klines else {}).get("time") or ""),
        latest_kline_close=(klines[-1] if klines else {}).get("close"),
        selected_tail_is_sure=bool(selected[-1].get("is_sure")) if selected else None,
        continuity_gaps=_continuity_gaps(selected),
        contract_validation=validation,
    )
    return {
        "bundle": bundle,
        "bsp": bsp,
        "payload": payload,
        "selected_input_l0": selected,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-l0", type=Path, required=True)
    parser.add_argument("--klines", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args()
    result = analyze(args.raw_l0, args.klines, limit=args.limit)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{SYMBOL}_{BASE_LEVEL}_recent_{args.limit}_L0_L1_BSP"
    bundle_path = args.output_dir / f"{stem}_bundle.json"
    bsp_path = args.output_dir / f"{stem}_bsp_l1_only.json"
    payload_path = args.output_dir / f"{stem}_analysis.json"
    input_path = args.output_dir / f"{stem}_input_l0.json"
    html_path = args.output_dir / f"{stem}_review.html"
    bundle_path.write_text(json.dumps(result["bundle"], ensure_ascii=False, indent=2), encoding="utf-8")
    bsp = dict(result["bsp"])
    raw_events = _rows(bsp, "events")
    bsp["events"] = [event for event in raw_events if str(event.get("target_level") or "") == "L1"]
    bsp["event_count"] = len(bsp["events"])
    bsp["filtered_out_event_count"] = len(raw_events) - len(bsp["events"])
    bsp_path.write_text(json.dumps(bsp, ensure_ascii=False, indent=2), encoding="utf-8")
    payload_path.write_text(json.dumps(result["payload"], ensure_ascii=False, indent=2), encoding="utf-8")
    input_path.write_text(json.dumps({"segments": result["selected_input_l0"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(build_l1_review_html(result["payload"]), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "ok",
                "html": str(html_path),
                "bundle": str(bundle_path),
                "bsp_l1_only": str(bsp_path),
                "analysis": str(payload_path),
                "input_l0": str(input_path),
                "input_l0_count": result["payload"]["input_l0_count"],
                "source_global_root_range": result["payload"]["source_global_root_range"],
                "level_counts": result["payload"]["level_counts"],
                "l1_event_count": result["payload"]["event_count"],
                "l1_event_codes": result["payload"]["code_counts"],
                "contract_passed": result["payload"]["contract_validation"].get("passed") is True,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0
