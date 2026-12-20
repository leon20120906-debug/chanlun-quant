from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Render a compact real-case L0-L4 chart with confirmed formal L1 BSP only."""

import argparse
import html
import json
from pathlib import Path
from typing import Any, Mapping

from generate_l1_bsp_signal_review_html import (
    LEVELS,
    _event_payload,
    _rows,
    _segment_payload,
)


CONFIRMED_STATES = {"NESTING_CONFIRMED", "TRIGGERED", "EMITTED"}


def build_actual_case_payload(
    bundle: Mapping[str, Any],
    bsp: Mapping[str, Any],
) -> dict[str, Any]:
    raw_levels = bundle.get("levels") or {}
    levels = {
        level: [
            compact
            for row in _rows(raw_levels.get(level))
            if (compact := _segment_payload(row)) is not None
        ]
        for level in LEVELS
    }
    roots = [
        int(root)
        for rows in levels.values()
        for row in rows
        for root in (row["root_start"], row["root_end"])
    ]
    if not roots:
        raise ValueError("official bundle has no L0-root provenance")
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
    events: list[dict[str, Any]] = []
    for raw in _rows(bsp, "events"):
        locator = dict(raw.get("locator_confirmation") or {})
        state = str(raw.get("analysis_state") or raw.get("state") or "")
        if (
            str(raw.get("target_level") or "") != "L1"
            or str(locator.get("status") or "") != "CONFIRMED"
            or state not in CONFIRMED_STATES
        ):
            continue
        event = _event_payload(
            raw,
            l0_by_idx=l0_by_idx,
            l1_by_idx=l1_by_idx,
            l0_rows=levels["L0"],
        )
        if event is not None:
            events.append(event)
    events.sort(key=lambda row: (int(row["anchor_root"]), str(row["bsp_code"])))
    manifest = dict(bundle.get("manifest") or {})
    return {
        "schema_version": "chan_bsp_actual_case_chart_v1",
        "symbol": str(bsp.get("symbol") or bundle.get("symbol") or ""),
        "base_level": str(bsp.get("base_level") or bundle.get("base_level") or ""),
        "root_min": min(roots),
        "root_max": max(roots),
        "root_count": max(roots) - min(roots) + 1,
        "levels": levels,
        "level_counts": {level: len(levels[level]) for level in LEVELS},
        "events": events,
        "event_count": len(events),
        "latest_market_time": str(bsp.get("latest_market_time") or ""),
        "snapshot_revision": str(bsp.get("snapshot_revision") or ""),
        "manifest_revision": str(
            bsp.get("manifest_revision") or manifest.get("revision") or ""
        ),
    }


def render_html(payload: Mapping[str, Any]) -> str:
    embedded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("</", "<\\/")
    counts = "".join(
        f"<span class='count {level.lower()}'>{level} {int(dict(payload['level_counts'])[level])}</span>"
        for level in LEVELS
    )
    title = (
        f"{html.escape(str(payload.get('symbol') or ''))} "
        f"{html.escape(str(payload.get('base_level') or ''))}"
    )
    template = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__｜L0-L4 买卖点案例</title>
<style>
:root{color-scheme:dark;--bg:#07111d;--panel:#0d1a2b;--grid:#22344a;--text:#e9f1fa}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.35 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1780px;margin:0 auto;padding:18px}header{display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
h1{font-size:22px;margin:0 12px 0 0}.counts,.levels,.windows{display:flex;gap:7px;align-items:center;flex-wrap:wrap}
.count,label,button{border:1px solid #29405a;background:#101f32;border-radius:7px;padding:6px 9px;color:#dce8f5}
label{cursor:pointer}button{cursor:pointer}button:hover{background:#19304a}button.active{border-color:#78c7ff;background:#173552}
input{accent-color:#79d4ff}.l0{color:#7f91a6}.l1{color:#35d4e6}.l2{color:#ffae28}.l3{color:#cb75ff}.l4{color:#f4f7fb}
#chart{width:100%;height:min(79vh,920px);min-height:620px;display:block;background:#081523;border:1px solid #21344b;border-radius:10px}
.hint{color:#8299af;font-size:12px;margin:8px 2px 0}
</style></head><body><main>
<header><h1>__TITLE__</h1><div class="counts">__COUNTS__</div>
<div class="levels">
<label class="l0"><input type="checkbox" data-level="L0" checked> L0</label>
<label class="l1"><input type="checkbox" data-level="L1" checked> L1</label>
<label class="l2"><input type="checkbox" data-level="L2" checked> L2</label>
<label class="l3"><input type="checkbox" data-level="L3" checked> L3</label>
<label class="l4"><input type="checkbox" data-level="L4" checked> L4</label>
</div>
<div class="windows"><button data-window="500" class="active">500</button><button data-window="250">250</button><button data-window="120">120</button><button id="left">←</button><button id="right">→</button></div>
</header>
<svg id="chart" viewBox="0 0 1680 900" preserveAspectRatio="none"></svg>
<div class="hint">实线：official L0-L4　▲买点　▼卖点　仅绘制已完成区间套确认的正式 L1 买卖点</div>
</main><script>
const data=__DATA__,levels=['L0','L1','L2','L3','L4'];
const colors={L0:'#71849a',L1:'#35d4e6',L2:'#ffae28',L3:'#cb75ff',L4:'#f4f7fb'};
const widths={L0:1.0,L1:2.6,L2:4.0,L3:5.6,L4:7.0},opacity={L0:.55,L1:.94,L2:.91,L3:.88,L4:.9};
const svg=document.getElementById('chart'),NS='http://www.w3.org/2000/svg';
let windowCount=Math.min(500,data.root_count),windowEnd=data.root_max;
function node(tag,a={},text=''){const n=document.createElementNS(NS,tag);for(const[k,v]of Object.entries(a))n.setAttribute(k,v);if(text)n.textContent=text;return n}
function tip(n,text){n.append(node('title',{},text))}
function clamp(v,a,b){return Math.max(a,Math.min(b,v))}
function timeAt(root){const row=data.levels.L0.find(s=>root>=s.root_start&&root<=s.root_end);return row?(root<=row.root_start?row.t1:row.t2):''}
function render(){
 svg.replaceChildren();const active=levels.filter(l=>document.querySelector(`[data-level="${l}"]`).checked);
 const xmin=Math.max(data.root_min,windowEnd-windowCount+1),xmax=Math.min(data.root_max,windowEnd);
 const rows=[];for(const lv of active)for(const s of data.levels[lv])if(s.root_end>=xmin&&s.root_start<=xmax)rows.push([lv,s]);
 const vals=[];for(const[,s]of rows)for(const v of [s.p1,s.p2,s.low,s.high])if(Number.isFinite(Number(v)))vals.push(Number(v));
 for(const e of data.events)if(e.anchor_root>=xmin&&e.anchor_root<=xmax)vals.push(Number(e.event_price));
 if(!vals.length)return;let lo=Math.min(...vals),hi=Math.max(...vals),pad=Math.max((hi-lo)*.06,.5);lo-=pad;hi+=pad;
 const W=1680,H=900,L=80,R=24,T=34,B=56,x=r=>L+(r-xmin)/(Math.max(1,xmax-xmin+1))*(W-L-R),y=p=>T+(hi-p)/(hi-lo)*(H-T-B);
 for(let i=0;i<=6;i++){const p=lo+(hi-lo)*i/6,yy=y(p);svg.append(node('line',{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#22344a','stroke-width':1}));svg.append(node('text',{x:10,y:yy+4,fill:'#7892ab','font-size':12},p.toFixed(2)))}
 for(let i=0;i<=8;i++){const r=Math.round(xmin+(xmax-xmin)*i/8),xx=x(r);svg.append(node('line',{x1:xx,y1:T,x2:xx,y2:H-B,stroke:'#15283c','stroke-width':1}));const label=(timeAt(r)||'').replaceAll('.','-').slice(0,10);svg.append(node('text',{x:xx,y:H-24,fill:'#7892ab','font-size':11,'text-anchor':'middle'},label||String(r)))}
 for(const lv of levels)if(active.includes(lv))for(const s of data.levels[lv])if(s.root_end>=xmin&&s.root_start<=xmax){const line=node('line',{x1:x(Math.max(xmin,s.root_start)),y1:y(Number(s.p1)),x2:x(Math.min(xmax,s.root_end)+1),y2:y(Number(s.p2)),stroke:colors[lv],'stroke-width':widths[lv],opacity:opacity[lv],'stroke-linecap':'round'});tip(line,`${lv} ${s.name||s.idx}｜${s.t1} → ${s.t2}｜${s.p1} → ${s.p2}`);svg.append(line)}
 for(const e of data.events)if(e.anchor_root>=xmin&&e.anchor_root<=xmax){const buy=e.side==='buy',cx=x(e.anchor_root+.5),cy=y(Number(e.event_price)),c=buy?'#35e394':'#ff5268';const d=buy?`M ${cx} ${cy-13} L ${cx+12} ${cy+9} L ${cx-12} ${cy+9} Z`:`M ${cx} ${cy+13} L ${cx+12} ${cy-9} L ${cx-12} ${cy-9} Z`;const marker=node('path',{d,fill:c,stroke:'#fff','stroke-width':2});tip(marker,`${e.bsp_code}｜${e.structure_time}｜${Number(e.event_price).toFixed(2)}`);svg.append(marker);svg.append(node('text',{x:cx+15,y:cy+(buy?-8:15),fill:c,'font-size':17,'font-weight':800},e.bsp_code))}
 svg.append(node('text',{x:L,y:20,fill:'#91a8bc','font-size':12},`${xmin}-${xmax}｜正式买卖点 ${data.event_count}`));
}
document.querySelectorAll('[data-level]').forEach(x=>x.onchange=render);
document.querySelectorAll('[data-window]').forEach(b=>b.onclick=()=>{windowCount=Math.min(Number(b.dataset.window),data.root_count);windowEnd=data.root_max;document.querySelectorAll('[data-window]').forEach(x=>x.classList.toggle('active',x===b));render()});
document.getElementById('left').onclick=()=>{windowEnd=clamp(windowEnd-Math.round(windowCount*.7),data.root_min+windowCount-1,data.root_max);render()};
document.getElementById('right').onclick=()=>{windowEnd=clamp(windowEnd+Math.round(windowCount*.7),data.root_min+windowCount-1,data.root_max);render()};
render();
</script></body></html>"""
    return (
        template.replace("__TITLE__", title)
        .replace("__COUNTS__", counts)
        .replace("__DATA__", embedded)
    )


def generate(bundle_path: Path, bsp_path: Path, output_path: Path) -> dict[str, Any]:
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bsp = json.loads(bsp_path.read_text(encoding="utf-8"))
    payload = build_actual_case_payload(bundle, bsp)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_html(payload), encoding="utf-8")
    return {
        "status": "complete",
        "output": str(output_path.resolve()),
        "level_counts": payload["level_counts"],
        "formal_confirmed_bsp_count": payload["event_count"],
        "formal_confirmed_codes": [row["bsp_code"] for row in payload["events"]],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--bsp", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            generate(args.bundle, args.bsp, args.output),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0
