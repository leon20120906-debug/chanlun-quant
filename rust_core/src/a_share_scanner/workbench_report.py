"""Self-contained, offline chart for the official 5M stock snapshot."""
from __future__ import annotations

import html
import json
from typing import Any, Mapping


def display_events(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    bundle = snapshot.get("event_bundle") or {}
    structure = snapshot.get("structure_bundle") or {}
    rows: list[dict[str, Any]] = []
    for raw in (snapshot.get("l0_signal_bundle") or {}).get("events") or []:
        screening = raw.get("stock_screening") or {}
        qualified = screening.get("qualified")
        rows.append({**raw, "target_level": raw.get("target_level") or raw.get("level") or "L0",
                     "display_bucket": "L0结构拒绝" if qualified is False else "L0结构确认"})
    for raw in (snapshot.get("l0_watch_bundle") or {}).get("events") or []:
        rows.append({**raw, "target_level": raw.get("target_level") or raw.get("level") or "L0",
                     "display_bucket": "L0一买观察"})
    sources = (("historical_morphology_events", "历史形态"), ("events", "快照识别"),
               ("prospective_tail_setups", "WATCH观察"))
    for key, label in sources:
        for raw in bundle.get(key) or []:
            rows.append({**raw, "display_bucket": label})
    event_by_id = {(row.get("event_id"), row.get("event_revision")): row for row in rows}
    online = snapshot.get("online") or {}
    seen: set[str] = set()
    current = {row.get("signal_id") for row in online.get("confirmed") or []}
    for raw in [*(online.get("confirmed") or []), *((online.get("snapshot") or {}).get("outbox") or []), *(online.get("outbox") or [])]:
        identity = str(raw.get("signal_id") or "")
        if identity and identity in seen:
            continue
        seen.add(identity)
        source = raw.get("event") or event_by_id.get((raw.get("event_id"), raw.get("event_revision"))) or {}
        rows.append({**source, **raw, "display_bucket": "回放确认" if online.get("replay") or snapshot.get("mode") == "replay" else "当下确认",
                     "display_new": identity in current})
    for row in rows:
        leg = row.get("critical_leg") or {}
        level = row.get("target_level") or row.get("level")
        segments = (structure.get("levels", {}).get(level, {}) or {}).get("segments") or []
        segment = next((s for s in segments if leg.get("segment_idx") is not None and s.get("idx") == leg.get("segment_idx")), {})
        row["display_event_time"] = (row.get("event_time") or row.get("structure_time") or row.get("anchor_time") or leg.get("t2") or segment.get("t2") or "")
        row["display_confirm_time"] = (row.get("signal_time") or row.get("decision_cutoff_time") or row.get("confirmed_at") or row.get("confirmation_time") or (row.get("locator_confirmation") or {}).get("confirmed_at") or (row.get("trigger") or {}).get("triggered_at") or "")
        row["display_price"] = next((v for v in (row.get("event_price"), row.get("price"), leg.get("p2"), segment.get("p2")) if isinstance(v, (int, float)) and not isinstance(v, bool)), None)
    return rows


def render_stock_report(snapshot: Mapping[str, Any]) -> str:
    data = json.dumps({**snapshot, "display_events": display_events(snapshot)}, ensure_ascii=False, allow_nan=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    title = html.escape(f"{snapshot.get('symbol', '')} {snapshot.get('name', '')} · 5M / {snapshot.get('rule_version', '当前正式规则')}")
    return _PAGE.replace("__TITLE__", title).replace("__DATA__", data)


_PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f5f1;color:#182c35;font-family:"Times New Roman",KaiTi,"楷体",serif}main{max-width:1500px;margin:auto;padding:22px}h1{margin:0 0 12px;font-size:27px}p{line-height:1.65;margin:8px 0}.card{background:white;border:1px solid #d8dfda;border-radius:10px;padding:16px;margin:14px 0}.toolbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap}button,select,input{font:inherit;padding:7px;border:1px solid #b7c5c2;border-radius:4px;background:white}button{cursor:pointer}label{white-space:nowrap}canvas{width:100%;height:550px;display:block}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:9px;text-align:left;border-bottom:1px solid #ddd;vertical-align:top}th{background:#edf2ef}#events{max-height:480px;overflow:auto}.muted{color:#58686b}.warn{color:#9b4f14}.legend span{margin-right:18px}#error{color:#a12826}.scroll{width:100%}code{overflow-wrap:anywhere}
</style><main><h1>__TITLE__</h1><div id="meta"></div><p id="error"></p>
<div class="card"><div class="toolbar"><strong>结构层</strong><select id="level"><option>L0</option><option>L1</option><option>L2</option><option>L3</option><option>L4</option></select><label><input type="checkbox" id="candles" checked>5分钟K线</label><label><input type="checkbox" id="centers" checked>中枢</label><label><input type="checkbox" id="signals" checked>买卖点</label><button id="recent">近200根K线</button><button id="all">全量</button><button id="zin">放大</button><button id="zout">缩小</button></div>
<p class="muted" id="counts"></p><canvas id="chart"></canvas><input class="scroll" type="range" id="position" min="0" value="0"><p id="hover" class="muted">移动鼠标查看K线时间与价格。中枢框为ZD–ZG；橙色虚线为发展中尾部，不向上投影。</p><p class="legend"><span style="color:#753a9b">● L0结构确认</span><span style="color:#a12826">● L0结构拒绝</span><span style="color:#b46b0c">● L0一买观察</span><span style="color:#2948a2">● 历史 / 快照识别</span><span style="color:#117b49">● 当下确认（仅在线记录）</span></p></div>
<div class="card"><h2>买点与卖点</h2><p id="signalSummary"></p><p class="muted">L0确认事件只有通过股票结构门槛且仍有效才进入推荐；默认买点龄上限为48根5分钟K线。结构拒绝仍保留为历史形态。L0一买观察未确认、可撤销，其暂定位置可能变化，“首次观察”记录前缀回放中实际首次发现时间。价格发生时间与信号确认时间分别展示，未记录的时间不推测。</p><div id="events"></div></div><div class="card"><p id="rule"></p></div></main>
<script id="snapshot" type="application/json">__DATA__</script><script>
'use strict';
const D=JSON.parse(document.getElementById('snapshot').textContent),$=id=>document.getElementById(id),B=D.structure_bundle||{},K=D.klines||[];
const escape=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stamp=s=>{if(!s)return NaN;return Date.parse(String(s).replace(/^(\d{4})\.(\d{2})\.(\d{2})/,'$1-$2-$3').replace(' ','T'))},time=k=>k.time||k.datetime||k.timestamp||k.closed_at;
const times=K.map(k=>stamp(time(k))),pos=t=>{const n=stamp(t);if(!Number.isFinite(n)||!times.length||n<times[0]||n>times[times.length-1])return null;let lo=0,hi=times.length-1;while(lo<hi){const m=(lo+hi)>>1;if(times[m]<n)lo=m+1;else hi=m}return lo};
const events=D.display_events||[],online=D.online||{};
const code=e=>e.bsp_code||e.signal_type||e.family||'—',label=e=>e.bsp_label||'',et=e=>e.display_event_time||'',ct=e=>e.display_confirm_time||'',price=e=>e.display_price===null?NaN:Number(e.display_price),color=e=>e.display_bucket==='L0结构确认'?'#753a9b':e.display_bucket==='L0结构拒绝'?'#a12826':['当下确认','回放确认'].includes(e.display_bucket)?'#117b49':['WATCH观察','L0一买观察'].includes(e.display_bucket)?'#b46b0c':'#2948a2';
const eventDetail=e=>{const f=e.freshness||{},s=e.stock_screening||{},bits=[];if(e.display_bucket==='L0一买观察')bits.push('首次观察：'+(e.first_seen_at||e.first_seen_market_time||'未知'));if(s.qualified===false)bits.push('结构不合格：'+JSON.stringify(s.reasons||[]));else if(s.qualified===true)bits.push('股票结构门槛：通过');if(f.event_age_bars!==undefined||f.max_event_age_bars!==undefined)bits.push('买点龄：'+(f.event_age_bars??'未知')+' / '+(f.max_event_age_bars??48)+' 根5M');if(f.confirmation_age_minutes!==undefined&&f.confirmation_age_minutes!==null)bits.push('确认龄：'+f.confirmation_age_minutes+' 分钟');if(e.current_price!==undefined&&e.current_price!==null)bits.push('当前价：'+e.current_price);if(e.entry_gap_pct!==undefined&&e.entry_gap_pct!==null)bits.push('当前价差：'+e.entry_gap_pct+'%');if((f.reasons||[]).length)bits.push('新鲜度：'+JSON.stringify(f.reasons));bits.push(JSON.stringify(e.invalidation||e.evidence||e.reason||e.trigger||e.actionability||{}));return bits.join('\n')};
$('meta').innerHTML=`<p>数据截止：<b>${escape(D.market_data_time||'无')}</b> · ${K.length} 根闭合5分钟K线 · 模式：${escape(D.mode||'snapshot')} · 在线状态：${escape(online.status||'无')}</p><p class="${D.stale?'warn':'muted'}">新鲜度：${escape(D.freshness||'未核验')}；预期最新K线：${escape(D.expected_market_data_time||'未知')}。生成时间：${escape(D.generated_at||'')}</p>`;
$('error').textContent=D.ok===false?D.reason||'分析失败':'';
$('rule').innerHTML=`划分规则：<code>${escape(D.rule_version||'')}</code><br>算法指纹：<code>${escape(D.algorithm_revision||'')}</code><br>结构契约：${escape(JSON.stringify(D.contract_validation||B.contract_validation||{}))}`;
$('signalSummary').textContent=`共 ${events.length} 条记录；L0结构确认 ${events.filter(e=>e.display_bucket==='L0结构确认').length}，L0结构拒绝 ${events.filter(e=>e.display_bucket==='L0结构拒绝').length}，L0一买观察 ${events.filter(e=>e.display_bucket==='L0一买观察').length}，历史/快照 ${events.filter(e=>['历史形态','快照识别'].includes(e.display_bucket)).length}，旧WATCH ${events.filter(e=>e.display_bucket==='WATCH观察').length}，在线累计确认 ${events.filter(e=>e.display_bucket==='当下确认').length}，回放确认 ${events.filter(e=>e.display_bucket==='回放确认').length}。没有买卖点是合法结果。`;
$('events').innerHTML=events.length?'<table><thead><tr><th>来源 / 推荐状态</th><th>类型 / 层</th><th>发生时间 / 价格</th><th>确认 / 首次观察</th><th>依据</th></tr></thead><tbody>'+events.map(e=>`<tr><td>${escape(e.display_bucket)}${e.display_new?'（本轮新增）':''}${e.recommendation_status?'<br>'+escape(e.recommendation_status):''}</td><td>${escape(code(e))}${label(e)?'<br>'+escape(label(e)):''} / ${escape(e.target_level||e.level||'—')}</td><td>${escape(et(e))}<br>${escape(e.display_price??'未记录')}</td><td>${escape(e.display_bucket==='L0一买观察'?(e.first_seen_at||e.first_seen_market_time||'未知'):(ct(e)||'未记录'))}</td><td style="white-space:pre-line">${escape(e.analysis_state||e.delivery_status||e.status||'')}<br>${escape(eventDetail(e))}</td></tr>`).join('')+'</tbody></table>':'<p>0 条买卖点记录。</p>';
let width=Math.min(200,K.length),start=Math.max(0,K.length-width),geo={};
const viewKey='stock-official-view-'+D.symbol;
try{const saved=JSON.parse(sessionStorage.getItem(viewKey)||'null');if(saved&&saved.restore){$('level').value=saved.level;width=saved.width;start=saved.start;sessionStorage.removeItem(viewKey)}}catch(e){}
function selected(){const l=$('level').value,report=(B.analysis_report?.levels||[]).find(r=>r.level===l),segments=B.levels?.[l]?.segments||[],units=report?.payload?.final_units||[],atoms=report?.payload?.segments||segments;return {l,segments,units,atoms}}
function draw(){const c=$('chart'),r=c.getBoundingClientRect(),dpr=window.devicePixelRatio||1;c.width=r.width*dpr;c.height=r.height*dpr;const g=c.getContext('2d');g.scale(dpr,dpr);const w=r.width,h=r.height,pad=65;g.clearRect(0,0,w,h);g.font='13px "Times New Roman",KaiTi';if(!K.length){g.fillText('暂无可绘制的K线',30,60);return}width=Math.max(1,Math.min(width,K.length));start=Math.max(0,Math.min(start,K.length-width));const end=start+width,view=K.slice(start,end),{l,segments,units,atoms}=selected();let low=Math.min(...view.map(k=>Number(k.low))),high=Math.max(...view.map(k=>Number(k.high))),gap=(high-low||1)*.09;low-=gap;high+=gap;const x=i=>pad+(i-start+.5)*(w-pad-18)/width,y=p=>h-44-(p-low)/(high-low)*(h-66);geo={pad,w,width,start};
for(let i=0;i<6;i++){const p=low+(high-low)*i/5;g.strokeStyle='#e7ece9';g.beginPath();g.moveTo(pad,y(p));g.lineTo(w-18,y(p));g.stroke();g.fillStyle='#58686b';g.fillText(p.toFixed(2),3,y(p)+4)}
g.save();g.beginPath();g.rect(pad,10,w-pad-18,h-52);g.clip();
if($('candles').checked)view.forEach((k,j)=>{const i=j+start;g.strokeStyle=g.fillStyle=Number(k.close)>=Number(k.open)?'#c14c49':'#278a70';g.beginPath();g.moveTo(x(i),y(Number(k.high)));g.lineTo(x(i),y(Number(k.low)));g.stroke();const bw=Math.max(1,Math.min(9,(w-pad-18)/width*.7));g.fillRect(x(i)-bw/2,Math.min(y(Number(k.open)),y(Number(k.close))),bw,Math.max(1,Math.abs(y(Number(k.open))-y(Number(k.close)))))});
const byIdx=new Map(atoms.map(s=>[Number(s.idx),s]));
if($('centers').checked)for(const z of B.centers_by_level?.[l]||[]){const a=byIdx.get(Number(z.start_seg_idx)),b=byIdx.get(Number(z.end_seg_idx)),i=pos(z.t1||a?.t1),j=pos(z.t2||b?.t2);if(i===null||j===null)continue;g.fillStyle='#47708b20';g.strokeStyle='#47708b88';g.fillRect(x(i),y(Number(z.zg)),x(j)-x(i),y(Number(z.zd))-y(Number(z.zg)));g.strokeRect(x(i),y(Number(z.zg)),x(j)-x(i),y(Number(z.zd))-y(Number(z.zg)))}
function line(s,col,dash=[]){const i=pos(s.t1),j=pos(s.t2);if(i===null||j===null||!Number.isFinite(Number(s.p1))||!Number.isFinite(Number(s.p2)))return;g.strokeStyle=col;g.lineWidth=2;g.setLineDash(dash);g.beginPath();g.moveTo(x(i),y(Number(s.p1)));g.lineTo(x(j),y(Number(s.p2)));g.stroke();g.setLineDash([]);g.lineWidth=1}
segments.forEach(s=>line(s,'#243d85',s.is_sure===false?[5,4]:[]));
const pending=units.filter(u=>u.completion_state==='forming'||String(u.unit_type).includes('pending'));
pending.forEach(u=>{const a=byIdx.get(Number(u.start_seg_idx)),b=byIdx.get(Number(u.end_seg_idx));if(a&&b)line({t1:a.t1,t2:b.t2,p1:u.start_price,p2:u.end_price},'#d58812',[7,4])});
if($('signals').checked)for(const e of events){if((e.target_level||e.level)&&String(e.target_level||e.level)!==l)continue;const i=pos(et(e)),p=price(e);if(i===null||!Number.isFinite(p))continue;g.fillStyle=color(e);g.beginPath();g.arc(x(i),y(p),4,0,Math.PI*2);g.fill();g.fillText(code(e),x(i)+5,y(p)-7)}g.restore();g.fillStyle='#58686b';g.fillText(String(time(view[0])||''),pad,h-17);g.textAlign='right';g.fillText(String(time(view[view.length-1])||''),w-18,h-17);g.textAlign='left';$('counts').textContent=`${l}：${segments.length} 根正式线段，${(B.centers_by_level?.[l]||[]).length} 个正式中枢，${pending.length} 个发展中尾部；显示第 ${start+1}–${end} 根K线。L1–L4为递归结构层，不是时间周期。`;$('position').max=String(K.length-width);$('position').value=String(start)}
for(const id of ['level','candles','centers','signals'])$(id).onchange=draw;
$('recent').onclick=()=>{width=Math.min(200,K.length);start=K.length-width;draw()};$('all').onclick=()=>{width=K.length;start=0;draw()};$('zin').onclick=()=>{const end=start+width;width=Math.max(20,Math.floor(width/2));start=Math.max(0,end-width);draw()};$('zout').onclick=()=>{const end=start+width;width=Math.min(K.length,width*2);start=Math.max(0,end-width);draw()};$('position').oninput=()=>{start=Number($('position').value);draw()};$('chart').onmousemove=e=>{const r=$('chart').getBoundingClientRect(),i=Math.floor((e.clientX-r.left-geo.pad)/(geo.w-geo.pad-18)*geo.width+geo.start),k=K[i];if(k)$('hover').textContent=`${time(k)}　开 ${k.open}　高 ${k.high}　低 ${k.low}　收 ${k.close}　成交量 ${k.volume??'—'}`};window.addEventListener('resize',draw);draw();
if(D.mode==='live'&&['http:','https:'].includes(location.protocol)){
 const hint=document.createElement('p');hint.className='muted';hint.textContent='本页每30秒检查已保存结果；持续行情计算需要启动 run_stock_v24_watch.cmd。网页本身不启动持续扫描。';$('meta').appendChild(hint);
 setInterval(async()=>{try{const r=await fetch('/api/stock/'+encodeURIComponent(D.symbol),{cache:'no-store'});if(!r.ok)return;const next=await r.json();if(next.market_data_time!==D.market_data_time||next.input_digest!==D.input_digest){try{sessionStorage.setItem(viewKey,JSON.stringify({restore:true,level:$('level').value,width,start}))}catch(e){}location.reload()}}catch(e){}},30000);
}
</script></html>'''
