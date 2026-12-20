"""Offline interactive charts for the daily A-share buy recommendations."""
from __future__ import annotations

import html
import json
import math
from typing import Any, Mapping, Sequence

from .buy_notification_policy import NOTIFICATION_POLICY, buy_notification_items


_BUY_CODES = ("1B", "2B", "3B")


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _target_fields(event: Mapping[str, Any]) -> dict[str, Any]:
    target = event.get("structural_target")
    target = target if isinstance(target, Mapping) else {}
    evidence = target.get("selected_evidence")
    evidence = evidence if isinstance(evidence, Mapping) else {}
    basis = str(
        event.get("target_basis")
        or target.get("basis")
        or target.get("price_basis")
        or ""
    )
    if not basis and evidence:
        kind = str(evidence.get("kind") or "")
        field = str(evidence.get("field") or "")
        basis = " / ".join(part for part in (kind, field) if part)
    return {
        "reference_price": _finite_number(
            event.get("target_reference_price", target.get("reference_price"))
        ),
        "target_price": _finite_number(
            event.get("target_price", target.get("target_price"))
        ),
        "target_space_pct": _finite_number(
            event.get("target_space_pct", target.get("target_space_pct"))
        ),
        "basis": basis,
        "status": str(event.get("target_status") or target.get("status") or ""),
        "unavailable_reason": str(
            event.get("target_unavailable_reason")
            or target.get("unavailable_reason")
            or ""
        ),
    }


def _event_payload(event: Mapping[str, Any], lane: str) -> dict[str, Any]:
    critical_leg = event.get("critical_leg")
    critical_leg = critical_leg if isinstance(critical_leg, Mapping) else {}
    if str(event.get("target_level") or "").upper() == "L1":
        proof = event.get("internal_termination_proof") or {}
        confirmation_time = event.get("fractal_confirmation_time") or dict(
            proof.get("endpoint_fractal") or {}
        ).get("evidence_time") or ""
    else:
        confirmation_time = (
            event.get("fractal_confirmation_time") or event.get("confirmation_time")
            or event.get("signal_time") or ""
        )
    return {
        "lane": lane,
        "symbol": str(event.get("symbol") or ""),
        "name": str(event.get("name") or ""),
        "bsp_code": str(event.get("bsp_code") or "").upper(),
        "target_level": str(event.get("target_level") or "L0").upper(),
        "event_time": str(
            event.get("event_time")
            or event.get("structure_time")
            or event.get("signal_time")
            or ""
        ),
        "event_price": _finite_number(
            event.get("event_price", event.get("signal_price"))
        ),
        "confirmation_time": str(
            confirmation_time if lane == "formal" else ""
        ),
        "event_id": str(event.get("event_id") or ""),
        "event_revision": str(event.get("event_revision") or ""),
        "pending_confirmation": (
            "待底分型确认" if event.get("prediction_readiness") == "ENDPOINT_FRACTAL_PENDING"
            else "待正式登记" if event.get("prediction_readiness") == "FORMAL_REGISTRATION_PENDING"
            else ""
        ),
        "native_segment_idx": _finite_number(
            critical_leg.get("native_segment_idx")
        ),
        "target": _target_fields(event),
    }


def _report_payload(scan: Mapping[str, Any], trade_date: str) -> dict[str, Any]:
    results = {
        str(result.get("symbol") or ""): result
        for result in scan.get("results") or []
        if isinstance(result, Mapping) and result.get("ok") is True
    }
    events: list[dict[str, Any]] = []
    for lane, source in (
        ("prediction", buy_notification_items(scan.get("prediction_signals") or [], predictions=True)),
        ("formal", buy_notification_items(scan.get("formal_signals") or [])),
    ):
        for raw in source:
            if not isinstance(raw, Mapping):
                continue
            code = str(raw.get("bsp_code") or "").upper()
            side = str(raw.get("side") or "").lower()
            symbol = str(raw.get("symbol") or "")
            if code not in _BUY_CODES or side != "buy" or symbol not in results:
                continue
            events.append(_event_payload(raw, lane))

    symbols: list[dict[str, Any]] = []
    for symbol in sorted({event["symbol"] for event in events}):
        result = results[symbol]
        chart = result.get("chart_snapshot")
        chart = dict(chart) if isinstance(chart, Mapping) else None
        symbol_events = [event for event in events if event["symbol"] == symbol]
        symbols.append(
            {
                "symbol": symbol,
                "name": str(result.get("name") or symbol_events[0].get("name") or ""),
                "market_data_time": str(result.get("market_data_time") or ""),
                "events": symbol_events,
                "chart": chart,
            }
        )
    return _json_safe(
        {
            "schema_version": "a_share_daily_buy_chart_report_v1",
            "trade_date": str(trade_date),
            "recommendation_level": str(scan.get("recommendation_level") or "L0").upper(),
            "notification_policy": NOTIFICATION_POLICY,
            "source_note": str(scan.get("chart_source_note") or ""),
            "rule_version": str(
                (scan.get("run_revision") or {}).get("rule_version") or ""
            ),
            "symbols": symbols,
        }
    )


def render_buy_chart_report(*, trade_date: str, scan: Mapping[str, Any]) -> str:
    """Return one self-contained HTML report for all verified daily buy rows."""

    payload = json.dumps(
        _report_payload(scan, trade_date),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    payload = (
        payload.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    title = html.escape(f"沪深A股每日买点结构图 {trade_date}")
    return _PAGE.replace("__TITLE__", title).replace("__DATA__", payload)


_PAGE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f2;color:#18313a;font-family:"Times New Roman",KaiTi,"楷体",serif}main{max-width:1640px;margin:auto;padding:20px}h1{margin:0 0 12px;font-size:27px}h2{margin:0 0 9px;font-size:21px}.card{background:#fff;border:1px solid #d7dfda;border-radius:9px;margin:13px 0;padding:15px}.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}button,input,select{font:inherit;border:1px solid #b5c2be;border-radius:4px;background:#fff;padding:7px 9px}button{cursor:pointer}.summary{color:#5c6d6e;line-height:1.7}.warn{color:#963f19}.grid{display:grid;grid-template-columns:minmax(310px,420px) 1fr;gap:14px}.list{max-height:720px;overflow:auto}.stock{display:block;width:100%;text-align:left;margin:0 0 8px;padding:10px;border:1px solid #d7dfda;border-radius:6px;background:#fff}.stock.active{border-color:#315aa0;background:#edf3ff}.tag{display:inline-block;padding:2px 7px;border-radius:12px;margin-right:5px;color:#fff;font-size:13px}.prediction{background:#9a641d}.formal{background:#18734e}.metric{font-family:"Times New Roman",KaiTi,"楷体",serif}.event-table{width:100%;border-collapse:collapse}.event-table th,.event-table td{border-bottom:1px solid #e1e6e3;text-align:left;padding:7px;vertical-align:top}.event-table th{background:#edf2ef}.chart-title{display:flex;justify-content:space-between;gap:10px;align-items:center;flex-wrap:wrap}canvas{display:block;width:100%;height:480px;border:1px solid #e1e6e3;background:#fff}.internal canvas{height:400px}.legend span{margin-right:18px;white-space:nowrap}.blue{color:#294d9b}.orange{color:#c07818}.purple{color:#753c99}.green{color:#177b53}.red{color:#bd4947}.empty{padding:35px;text-align:center;color:#637273}.scroll{width:100%;padding:0}.help{line-height:1.7;color:#5c6d6e}@media(max-width:980px){.grid{grid-template-columns:1fr}.list{max-height:340px}canvas{height:410px}}
</style>
</head>
<body><main>
<h1>__TITLE__</h1>
<p class="summary">仅展示正式确认买点与临近确认预测；临近确认须内部结构及背驰等条件已通过，仅缺同端点底分型或正式登记。完整预测诊断保留在本地日报。结构时间属于拐点K线；底分型证据时间来自右侧K线闭合，不代表历史首次发现记录。</p>
<div id="meta" class="card summary"></div>
<div class="grid">
<aside class="card">
<div class="toolbar"><input id="search" type="search" placeholder="搜索代码或名称"><select id="code"><option value="">全部买点</option><option>1B</option><option>2B</option><option>3B</option></select><select id="lane"><option value="">临近确认和正式</option><option value="prediction">仅临近确认</option><option value="formal">仅正式</option></select></div>
<p id="listCount" class="summary"></p><div id="stocks" class="list"></div>
</aside>
<section>
<div class="card"><div id="stockHead"></div><div id="events"></div></div>
<div id="missing" class="card empty" hidden></div>
<div id="charts">
<div class="card"><div class="chart-title"><h2>整体线段走势</h2><div class="toolbar"><label><input id="showL1" type="checkbox" checked> L1波段与中枢</label><button data-view="all">全量</button><button data-view="recent">近200根</button><button data-view="in">放大</button><button data-view="out">缩小</button></div></div><p class="help">蓝线是原生线段，青色粗线是当前选中的线段，橙线是L0走势划分，浅蓝框是L0中枢；紫色粗线和淡紫框是正式L1波段与中枢，可点击开关对照。虚线表示线段未确认或走势仍在形成。棕色圆点是临近确认预测，绿色圆点是正式确认，绿色虚线是结构目标价。点击“定位买点线段”可查看买点末端的内部K线和笔。</p><canvas id="overall"></canvas><input id="overallPosition" class="scroll" type="range" min="0" value="0"><p id="overallHover" class="summary">移动鼠标查看K线。</p></div>
<div class="card internal"><div class="chart-title"><h2>线段内部K线与笔结构</h2><select id="segment"></select></div><p class="help">本图只展示所选原生线段覆盖的K线。紫线是原始笔，浅蓝框是复用正式分析流程已有的内部笔中枢观察，橙线是中枢间连接，橙色虚线是当前可撤销离开段。默认选择最后一个线段，也可在整体图中点击线段切换。内部观察不等于正式的下一级走势确认。</p><canvas id="internal"></canvas><p id="internalHover" class="summary">移动鼠标查看内部K线。</p></div>
</div>
</section></div>
</main>
<script id="payload" type="application/json">__DATA__</script>
<script>
'use strict';
const REPORT=JSON.parse(document.getElementById('payload').textContent);
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const num=value=>{
  if(value===null||value===undefined||value===''||typeof value==='boolean')return null;
  const n=Number(value);return Number.isFinite(n)?n:null;
};
const price=value=>num(value)===null?'—':Number(value).toFixed(2).replace(/\.00$/,'');
const timeOf=bar=>bar.time||bar.closed_at||bar.datetime||bar.timestamp||'';
let visible=[...REPORT.symbols], selected=null, overall={start:0,width:0,geometry:null};
const timeIndices=new WeakMap();

function timeKey(value){
  if(value===null||value===undefined)return '';
  const key=String(value).trim().replace('T',' ').slice(0,19);
  return key.slice(0,10).replace(/\./g,'-')+key.slice(10);
}

function exactBarIndex(stock,time){
  if(!stock?.chart||!time)return null;
  let index=timeIndices.get(stock);
  if(!index){
    index=new Map();
    (stock.chart.klines||[]).forEach((bar,position)=>{
      const key=timeKey(timeOf(bar));
      if(key&&!index.has(key))index.set(key,position);
    });
    timeIndices.set(stock,index);
  }
  const position=index.get(timeKey(time));
  return position===undefined?null:position;
}

function eventTarget(target){
  if(target.target_price===null)return `参考收盘 <span class="metric">${price(target.reference_price)}</span><br><span class="warn">${esc(target.unavailable_reason||'暂无正向结构空间')}</span><br>${esc(target.basis)}`;
  const space=target.target_space_pct===null?'—':Number(target.target_space_pct).toFixed(2)+'%';
  return `参考收盘 <span class="metric">${price(target.reference_price)}</span>　目标 <span class="metric">${price(target.target_price)}</span>　上行空间 <span class="metric">${space}</span><br>${esc(target.basis||'取价依据未记录')}`;
}

function filteredEvents(stock){
  const code=$('code').value,lane=$('lane').value;
  return stock.events.filter(event=>(!code||event.bsp_code===code)&&(!lane||event.lane===lane));
}

function applyFilters(){
  const query=$('search').value.trim().toLowerCase();
  visible=REPORT.symbols.filter(stock=>{
    const found=!query||(stock.symbol+' '+stock.name).toLowerCase().includes(query);
    return found&&filteredEvents(stock).length>0;
  });
  if(!visible.some(stock=>stock.symbol===selected?.symbol))selected=visible[0]||null;
  renderList();renderSelected();
}

function renderList(){
  $('listCount').textContent=`显示 ${visible.length} 只，${visible.reduce((sum,stock)=>sum+filteredEvents(stock).length,0)} 条买点`;
  $('stocks').innerHTML=visible.length?visible.map(stock=>{
    const tags=filteredEvents(stock).map(event=>`<span class="tag ${event.lane}">${event.lane==='formal'?'正式':'临近确认'} ${esc(event.bsp_code)}</span>`).join('');
    return `<button class="stock ${stock.symbol===selected?.symbol?'active':''}" data-symbol="${esc(stock.symbol)}"><b>${esc(stock.name||stock.symbol)}</b> <span class="metric">${esc(stock.symbol)}</span><br>${tags}</button>`;
  }).join(''):'<p class="empty">没有符合筛选条件的买点。</p>';
  document.querySelectorAll('.stock').forEach(button=>button.onclick=()=>{
    selected=REPORT.symbols.find(stock=>stock.symbol===button.dataset.symbol)||null;
    renderList();renderSelected();
  });
}

function renderSelected(){
  if(!selected){$('stockHead').innerHTML='<h2>没有可显示的买点</h2>';$('events').innerHTML='';$('charts').hidden=true;$('missing').hidden=true;return;}
  $('stockHead').innerHTML=`<h2>${esc(selected.name||selected.symbol)} <span class="metric">${esc(selected.symbol)}</span></h2><p class="summary">买点级别 ${esc(REPORT.recommendation_level||'L0')} · 行情截止 ${esc(selected.market_data_time||'未记录')}</p>`;
  const events=filteredEvents(selected);
  $('events').innerHTML='<table class="event-table"><thead><tr><th>状态</th><th>类型</th><th>结构发生 / 价格</th><th>底分型证据时间</th><th>结构目标</th><th>来源线段</th></tr></thead><tbody>'+events.map((event,index)=>{
    const segmentIndex=eventSegmentIndex(event),disabled=segmentIndex===null?' disabled title="买点没有唯一绑定的原生线段"':'';
    return `<tr><td><span class="tag ${event.lane}">${event.lane==='formal'?'正式确认':'临近确认'}</span></td><td>${esc(event.bsp_code)}</td><td>${esc(event.event_time||'未记录')} / <span class="metric">${price(event.event_price)}</span></td><td>${esc(event.lane==='prediction'?(event.pending_confirmation||'待正式确认'):event.confirmation_time||'未记录')}</td><td>${eventTarget(event.target)}</td><td><button class="locate-event" data-event-index="${index}"${disabled}>定位买点线段</button></td></tr>`;
  }).join('')+'</tbody></table>';
  document.querySelectorAll('.locate-event').forEach(button=>button.onclick=()=>locateEventSegment(events[Number(button.dataset.eventIndex)]));
  if(!selected.chart||!Array.isArray(selected.chart.klines)||!selected.chart.klines.length){
    $('missing').hidden=false;$('missing').textContent='本条推荐没有保存结构图快照。买点和目标数据仍可查看，图形不做推测。';$('charts').hidden=true;return;
  }
  $('missing').hidden=true;$('charts').hidden=false;
  prepareSegments();
  const bars=selected.chart.klines;
  overall.width=bars.length;overall.start=0;
  drawOverall();drawInternal();
}

function eventSegmentIndex(event){
  const nativeIdx=num(event?.native_segment_idx),segments=selected?.chart?.segments||[];
  if(nativeIdx===null)return null;
  const matches=[];
  segments.forEach((segment,index)=>{if(num(segment.native_idx)===nativeIdx)matches.push(index)});
  return matches.length===1?matches[0]:null;
}

function locateEventSegment(event){
  const segmentIndex=eventSegmentIndex(event);
  if(segmentIndex===null)return;
  const segments=selected.chart.segments||[],segment=segments[segmentIndex],bars=selected.chart.klines||[];
  $('segment').value=String(segmentIndex);
  const begin=Math.max(0,Number(segment.begin_idx??0)),end=Math.min(bars.length-1,Number(segment.end_idx??begin));
  const viewEnd=overall.start+overall.width;
  if(begin<overall.start||end>=viewEnd){
    const span=Math.max(1,end-begin+1),padding=Math.max(10,Math.floor(span*.2));
    overall.width=Math.min(bars.length,Math.max(overall.width,span+padding*2));
    overall.start=Math.max(0,Math.min(begin-padding,bars.length-overall.width));
  }
  drawOverall();drawInternal();
  $('segment').scrollIntoView({behavior:'smooth',block:'center'});
}

function prepareSegments(){
  const segments=selected.chart.segments||[];
  $('segment').innerHTML=segments.map((segment,index)=>`<option value="${index}">线段 ${esc(segment.idx??index+1)}　${esc(segment.t1||'')} → ${esc(segment.t2||'')}　${segment.is_sure===false?'未确认':'确认'}</option>`).join('');
  if(segments.length)$('segment').value=String(segments.length-1);
}

function bounds(bars,lines=[]){
  const values=[];
  bars.forEach(bar=>values.push(num(bar.low),num(bar.high)));
  lines.forEach(line=>values.push(num(line.p1),num(line.p2)));
  const finite=values.filter(value=>value!==null);
  let low=Math.min(...finite),high=Math.max(...finite);
  if(!finite.length){low=0;high=1}
  const gap=(high-low||1)*.08;
  return {low:low-gap,high:high+gap};
}

function setupCanvas(canvas){
  const rect=canvas.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
  canvas.width=Math.max(1,Math.floor(rect.width*dpr));canvas.height=Math.max(1,Math.floor(rect.height*dpr));
  const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);ctx.clearRect(0,0,rect.width,rect.height);ctx.font='13px "Times New Roman",KaiTi';
  return {ctx,width:rect.width,height:rect.height,pad:62};
}

function drawAxes(env,range){
  const {ctx,width,height,pad}=env;
  const y=value=>height-34-(value-range.low)/(range.high-range.low)*(height-52);
  for(let index=0;index<6;index++){
    const value=range.low+(range.high-range.low)*index/5;
    ctx.strokeStyle='#e6ebe8';ctx.beginPath();ctx.moveTo(pad,y(value));ctx.lineTo(width-15,y(value));ctx.stroke();
    ctx.fillStyle='#5c6d6e';ctx.fillText(value.toFixed(2),3,y(value)+4);
  }
  return y;
}

function drawCandles(env,bars,offset,x,y,alpha=1,spanCount=bars.length){
  const {ctx,width,pad}=env,step=(width-pad-15)/Math.max(1,spanCount),body=Math.max(1,Math.min(8,step*.65));
  ctx.save();ctx.globalAlpha=alpha;
  bars.forEach((bar,local)=>{
    const index=offset+local,px=x(index),open=num(bar.open),close=num(bar.close),high=num(bar.high),low=num(bar.low);
    if([open,close,high,low].some(value=>value===null))return;
    ctx.strokeStyle=ctx.fillStyle=close>=open?'#bd4947':'#25866b';ctx.beginPath();ctx.moveTo(px,y(high));ctx.lineTo(px,y(low));ctx.stroke();
    ctx.fillRect(px-body/2,Math.min(y(open),y(close)),body,Math.max(1,Math.abs(y(open)-y(close))));
  });
  ctx.restore();
}

function drawLine(ctx,x,y,line,color,width=2,dashed=false){
  const a=num(line.p1),b=num(line.p2),i=num(line.begin_idx??line.begin_bar_idx),j=num(line.end_idx??line.end_bar_idx);
  if([a,b,i,j].some(value=>value===null))return;
  ctx.strokeStyle=color;ctx.lineWidth=width;ctx.setLineDash(dashed?[7,4]:[]);ctx.beginPath();ctx.moveTo(x(i),y(a));ctx.lineTo(x(j),y(b));ctx.stroke();ctx.setLineDash([]);ctx.lineWidth=1;
}

function drawOverall(){
  if(!selected?.chart)return;
  const all=selected.chart.klines||[],segments=selected.chart.segments||[],atoms=selected.chart.atoms||[],units=selected.chart.units||[],centers=selected.chart.centers||[];
  overall.width=Math.max(1,Math.min(overall.width||all.length,all.length));overall.start=Math.max(0,Math.min(overall.start,all.length-overall.width));
  const end=overall.start+overall.width,bars=all.slice(overall.start,end),env=setupCanvas($('overall'));
  const events=filteredEvents(selected);
  const completeUnits=units.filter(unit=>unit.unit_type==='walk'&&unit.completion_state==='complete');
  const pendingUnits=units.filter(unit=>unit.unit_type==='boundary_pending');
  const visibleTargets=events.map(event=>{
    const index=exactBarIndex(selected,event.event_time),target=num(event.target?.target_price);
    return index!==null&&index>=overall.start&&index<end&&target!==null?{p1:target,p2:target}:null;
  }).filter(Boolean);
  const range=bounds(bars,visibleTargets),y=drawAxes(env,range),x=index=>env.pad+(index-overall.start+.5)*(env.width-env.pad-15)/overall.width;
  overall.geometry={...env,x,y};
  env.ctx.save();env.ctx.beginPath();env.ctx.rect(env.pad,7,env.width-env.pad-15,env.height-41);env.ctx.clip();
  drawCandles(env,bars,overall.start,x,y);
  const atomByIdx=new Map(atoms.map(atom=>[Number(atom.idx),atom]));
  centers.forEach(center=>{
    const members=center.segment_indices||center.member_segment_indices||[];
    const first=atomByIdx.get(Number(center.start_seg_idx??members[0])),last=atomByIdx.get(Number(center.end_seg_idx??members.at(-1)));
    if(!first||!last)return;
    const left=exactBarIndex(selected,first.t1),right=exactBarIndex(selected,last.t2),zd=num(center.zd),zg=num(center.zg);
    if([left,right,zd,zg].some(value=>value===null))return;
    env.ctx.fillStyle='#46789a22';env.ctx.strokeStyle='#46789a88';env.ctx.fillRect(x(left),y(zg),x(right)-x(left),y(zd)-y(zg));env.ctx.strokeRect(x(left),y(zg),x(right)-x(left),y(zd)-y(zg));
  });
  const selectedSegment=Number($('segment').value||0);
  segments.forEach((segment,index)=>{
    if(Number(segment.end_idx)<overall.start||Number(segment.begin_idx)>=end)return;
    drawLine(env.ctx,x,y,segment,index===selectedSegment?'#0b7d91':'#294d9b',index===selectedSegment?4:2.2,segment.is_sure===false);
  });
  [...completeUnits,...pendingUnits].forEach(unit=>{
    const first=atomByIdx.get(Number(unit.start_seg_idx??unit.segment_indices?.[0])),last=atomByIdx.get(Number(unit.end_seg_idx??unit.segment_indices?.at(-1)));
    if(!first||!last)return;
    const line={begin_idx:exactBarIndex(selected,first.t1),end_idx:exactBarIndex(selected,last.t2),p1:unit.start_price??first.p1,p2:unit.end_price??last.p2};
    const forming=unit.unit_type==='boundary_pending';
    drawLine(env.ctx,x,y,line,'#c07818',3,forming);
  });
  if($('showL1').checked){
    const l1Segments=selected.chart.l1_segments||[],l1Centers=selected.chart.l1_centers||[];
    const l1ByIdx=new Map(l1Segments.map(segment=>[Number(segment.idx),segment]));
    l1Centers.forEach(center=>{
      const members=center.segment_indices||center.member_segment_indices||[];
      const first=l1ByIdx.get(Number(center.start_seg_idx??members[0])),last=l1ByIdx.get(Number(center.end_seg_idx??members.at(-1)));
      if(!first||!last)return;
      const left=exactBarIndex(selected,first.t1),right=exactBarIndex(selected,last.t2),zd=num(center.zd),zg=num(center.zg);
      if([left,right,zd,zg].some(value=>value===null))return;
      env.ctx.fillStyle='#753c991a';env.ctx.strokeStyle='#753c99aa';env.ctx.fillRect(x(left),y(zg),x(right)-x(left),y(zd)-y(zg));env.ctx.strokeRect(x(left),y(zg),x(right)-x(left),y(zd)-y(zg));
    });
    l1Segments.forEach(segment=>drawLine(env.ctx,x,y,{...segment,begin_idx:exactBarIndex(selected,segment.t1),end_idx:exactBarIndex(selected,segment.t2)},'#753c99',4,segment.is_sure===false));
    (selected.chart.l1_preview_segments||[]).forEach(segment=>drawLine(env.ctx,x,y,{...segment,begin_idx:exactBarIndex(selected,segment.t1),end_idx:exactBarIndex(selected,segment.t2)},'#753c99',4,true));
  }
  events.forEach(event=>{
    const index=exactBarIndex(selected,event.event_time),eventPrice=num(event.event_price);
    if(index===null||index<overall.start||index>=end||eventPrice===null)return;
    env.ctx.fillStyle=event.lane==='formal'?'#177b53':'#9a641d';env.ctx.beginPath();env.ctx.arc(x(index),y(eventPrice),5,0,Math.PI*2);env.ctx.fill();env.ctx.fillText(event.bsp_code,x(index)+6,y(eventPrice)-7);
    const target=num(event.target?.target_price);
    if(target!==null){env.ctx.strokeStyle='#177b53';env.ctx.setLineDash([5,4]);env.ctx.beginPath();env.ctx.moveTo(x(index),y(target));env.ctx.lineTo(env.width-15,y(target));env.ctx.stroke();env.ctx.setLineDash([]);env.ctx.fillStyle='#177b53';env.ctx.textAlign='right';env.ctx.fillText('目标 '+price(target),env.width-18,y(target)-5);env.ctx.textAlign='left'}
  });
  env.ctx.restore();
  $('overallPosition').max=String(Math.max(0,all.length-overall.width));$('overallPosition').value=String(overall.start);
  $('overallHover').textContent=`显示第 ${overall.start+1}–${end} 根，共 ${all.length} 根K线；${segments.length} 根原生线段，${completeUnits.length} 段已完成L0走势，${pendingUnits.length} 段生成中，${units.length-completeUnits.length-pendingUnits.length} 段历史前缀或残留，${centers.length} 个L0中枢。`;
}

function drawInternal(){
  if(!selected?.chart)return;
  const chart=selected.chart,segments=chart.segments||[],selectedIndex=Number($('segment').value||0),segment=segments[selectedIndex];
  const env=setupCanvas($('internal'));
  if(!segment){env.ctx.fillStyle='#637273';env.ctx.fillText('没有可显示的原生线段。',25,55);return}
  const start=Math.max(0,Number(segment.begin_idx??0)),end=Math.min(chart.klines.length-1,Number(segment.end_idx??start));
  const viewEnd=selectedIndex===segments.length-1?chart.klines.length-1:end;
  const bars=chart.klines.slice(start,viewEnd+1),covered=chart.klines.slice(start,end+1),tail=chart.klines.slice(end+1,viewEnd+1),members=new Set((segment.constituent_stroke_indices||[]).map(Number));
  const strokes=(chart.strokes||[]).filter(stroke=>members.size?members.has(Number(stroke.idx)):Number(stroke.begin_bar_idx)>=start&&Number(stroke.end_bar_idx)<=end);
  const observation=chart.internal_by_native_idx?.[String(segment.native_idx)],observationValid=observation?.source_binding?.valid===true;
  const observationLines=observationValid?[...(observation.intercenter_connectors||[]),...(observation.current_terminal_interval?[observation.current_terminal_interval]:[])]:[];
  const range=bounds(bars,[...strokes,...observationLines]),y=drawAxes(env,range),x=index=>env.pad+(index-start+.5)*(env.width-env.pad-15)/Math.max(1,bars.length);
  drawCandles(env,covered,start,x,y,1,bars.length);drawCandles(env,tail,end+1,x,y,.28,bars.length);
  const strokeByIdx=new Map(strokes.map(stroke=>[Number(stroke.idx),stroke]));
  if(observationValid){
    (observation.centers||[]).forEach(center=>{
      const ids=(center.member_stroke_indices||center.core_stroke_indices||[]).map(Number),first=strokeByIdx.get(ids[0]),last=strokeByIdx.get(ids.at(-1));
      const left=num(first?.begin_bar_idx),right=num(last?.end_bar_idx),zd=num(center.zd),zg=num(center.zg);
      if([left,right,zd,zg].some(value=>value===null))return;
      env.ctx.fillStyle='#46789a22';env.ctx.strokeStyle='#46789a99';env.ctx.fillRect(x(left),y(zg),x(right)-x(left),y(zd)-y(zg));env.ctx.strokeRect(x(left),y(zg),x(right)-x(left),y(zd)-y(zg));
    });
    (observation.intercenter_connectors||[]).forEach(connector=>{
      drawLine(env.ctx,x,y,{begin_idx:exactBarIndex(selected,connector.t1),end_idx:exactBarIndex(selected,connector.t2),p1:connector.p1,p2:connector.p2},'#c07818',3,false);
    });
    const current=observation.current_terminal_interval;
    if(current)drawLine(env.ctx,x,y,{begin_idx:exactBarIndex(selected,current.t1),end_idx:exactBarIndex(selected,current.t2),p1:current.p1,p2:current.p2},'#c07818',3,true);
  }
  strokes.forEach(stroke=>drawLine(env.ctx,x,y,stroke,'#753c99',2.5,stroke.is_sure===false||stroke.is_virtual===true));
  if(tail.length){env.ctx.strokeStyle='#8b9894';env.ctx.setLineDash([5,4]);env.ctx.beginPath();env.ctx.moveTo(x(end+.5),8);env.ctx.lineTo(x(end+.5),env.height-34);env.ctx.stroke();env.ctx.setLineDash([]);env.ctx.fillStyle='#5c6d6e';env.ctx.fillText('线段结束 / 后续尾部',x(end+.5)+5,22)}
  const centerCount=observationValid?(observation.centers||[]).length:0;
  const observationText=observationValid?(centerCount?`内部笔中枢观察划分：${centerCount} 个中枢，末端待确认。`:`内部观察证据不足，尚未形成中枢；${(observation.reasons||[]).join('、')||'原因未记录'}。`):'内部观察没有有效来源绑定，页面不推测内部走势。';
  $('internalHover').textContent=`线段 ${segment.idx??selectedIndex+1}：${segment.t1||''} → ${segment.t2||''}，段内 ${covered.length} 根K线、${strokes.length} 笔${tail.length?'，结束后保留 '+tail.length+' 根尾部K线至当前收盘':''}；${segment.is_sure===false?'线段未确认':'线段已确认'}。${observationText}`;
  $('internal').onmousemove=event=>showBarHover(event,$('internal'),env,bars,start,x,$('internalHover'));
}

function showBarHover(event,canvas,env,bars,offset,x,target){
  const rect=canvas.getBoundingClientRect(),step=(env.width-env.pad-15)/Math.max(1,bars.length),index=Math.floor((event.clientX-rect.left-env.pad)/step);
  const bar=bars[index];if(!bar)return;
  target.textContent=`${timeOf(bar)}　开 ${price(bar.open)}　高 ${price(bar.high)}　低 ${price(bar.low)}　收 ${price(bar.close)}　成交量 ${bar.volume??'—'}`;
}

$('search').oninput=applyFilters;$('code').onchange=applyFilters;$('lane').onchange=applyFilters;
$('segment').onchange=()=>{drawOverall();drawInternal()};$('overallPosition').oninput=()=>{overall.start=Number($('overallPosition').value);drawOverall()};
document.querySelectorAll('[data-view]').forEach(button=>button.onclick=()=>{
  const count=selected?.chart?.klines?.length||0,action=button.dataset.view,end=overall.start+overall.width;
  if(action==='all'){overall.width=count;overall.start=0}
  if(action==='recent'){overall.width=Math.min(200,count);overall.start=count-overall.width}
  if(action==='in'){overall.width=Math.max(20,Math.floor(overall.width/2));overall.start=Math.max(0,end-overall.width)}
  if(action==='out'){overall.width=Math.min(count,overall.width*2);overall.start=Math.max(0,end-overall.width)}
  drawOverall();
});
$('overall').onclick=event=>{
  const geometry=overall.geometry,segments=selected?.chart?.segments||[];if(!geometry||!segments.length)return;
  const rect=$('overall').getBoundingClientRect(),cursorX=event.clientX-rect.left,cursorY=event.clientY-rect.top;
  let best=0,distance=Infinity;
  segments.forEach((segment,index)=>{
    if(Number(segment.end_idx)<overall.start||Number(segment.begin_idx)>=overall.start+overall.width)return;
    const x1=geometry.x(Number(segment.begin_idx)),y1=geometry.y(Number(segment.p1)),x2=geometry.x(Number(segment.end_idx)),y2=geometry.y(Number(segment.p2));
    const dx=x2-x1,dy=y2-y1,lengthSquared=dx*dx+dy*dy;
    const ratio=lengthSquared?Math.max(0,Math.min(1,((cursorX-x1)*dx+(cursorY-y1)*dy)/lengthSquared)):0;
    const gap=Math.hypot(cursorX-(x1+ratio*dx),cursorY-(y1+ratio*dy));if(gap<distance){best=index;distance=gap}
  });
  $('segment').value=String(best);drawOverall();drawInternal();
};
$('overall').onmousemove=event=>{
  const bars=selected?.chart?.klines||[],geometry=overall.geometry;if(!geometry)return;
  showBarHover(event,$('overall'),geometry,bars.slice(overall.start,overall.start+overall.width),overall.start,geometry.x,$('overallHover'));
};
$('showL1').addEventListener('change',()=>{if(selected?.chart)drawOverall()});
window.addEventListener('resize',()=>{if(selected?.chart){drawOverall();drawInternal()}});
$('meta').innerHTML=`交易日 <b class="metric">${esc(REPORT.trade_date)}</b>　规则版本 <span class="metric">${esc(REPORT.rule_version||'未记录')}</span><br>页面只展示分析通过且进入当日1B、2B、3B临近确认预测或正式确认的股票。图表使用本轮保存的闭合5分钟K线与结构快照，离线打开不会刷新行情。${REPORT.source_note?'<br>'+esc(REPORT.source_note):''}`;
applyFilters();
</script>
</body></html>'''


__all__ = ["render_buy_chart_report"]
