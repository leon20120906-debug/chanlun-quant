"""Read a V24 bundle and write a local, non-trading nested BSP report."""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "delivery" / "src"))
from chan_recursive_engine.production_api import analyze_nested_bsp
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision

DEFAULT_BUNDLE = ROOT / "var/v24_tail_200_five/evidence/XAUUSD_KL_TYPE_K_1M/bundle.json"


def read_klines(path):
    if path is None:
        return []
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(payload, dict):
        payload = payload.get("klines", payload.get("data", []))
    if not isinstance(payload, list):
        raise ValueError("K线必须为CSV或JSON数组/klines数组")
    return payload


def render_report(bundle, result):
    payload = {"result": result, "segments": bundle.get("levels", {}).get("L1", {}).get("segments", []),
               "centers": bundle.get("centers_by_level", {}).get("L1", [])}
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    title = html.escape(str(result.get("symbol", "")))
    return TEMPLATE.replace("__TITLE__", title).replace("__DATA__", data)


def run(bundle_path, output_dir, *, klines_path=None, direction_policy="with_trend", observed_at=None):
    raw = bundle_path.read_bytes()
    bundle = json.loads(raw.decode("utf-8-sig"))
    source_revision = bundle.get("manifest", {}).get("algorithm_revision")
    current_revision = sidepath_algorithm_revision()
    if source_revision != current_revision:
        raise ValueError("bundle算法指纹与当前V24源码不一致，请使用当前正式结果")
    result = analyze_nested_bsp(bundle, klines=read_klines(klines_path),
                                direction_policy=direction_policy, observed_at=observed_at)
    result["delivery"] = {"bundle_path": str(bundle_path.resolve()),
        "bundle_sha256": hashlib.sha256(raw).hexdigest(),
        "klines_path": str(klines_path.resolve()) if klines_path else None,
        "source_algorithm_revision": source_revision,
        "current_algorithm_revision": current_revision,
        "execution_enabled": False,
        "generated_at": datetime.now(timezone.utc).isoformat()}
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "signals.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    (output_dir / "report.html").write_text(render_report(bundle, result), encoding="utf-8")
    return result


TEMPLATE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>区间套买卖点 · __TITLE__</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f4f7;color:#182b3a;font-family:"Times New Roman","KaiTi","楷体",serif}main{max-width:1440px;margin:auto;padding:28px}h1{font-size:28px;margin:0 0 10px}h2{font-size:21px}.muted{color:#526677}p{line-height:1.6}.card{background:white;border:1px solid #d7dfe7;border-radius:8px;padding:18px;margin:16px 0}.chips{display:flex;flex-wrap:wrap;gap:10px}.chip{padding:8px 14px;background:#e9eff4;border-radius:5px}button,select{font:inherit;padding:7px;background:white;border:1px solid #b5c5cf;border-radius:4px}svg{width:100%;height:360px;background:#fafcfd}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:9px;border-bottom:1px solid #e1e6ea;font-weight:normal}th{color:#506474;background:#edf3f6}tr[data-i]{cursor:pointer}tr[data-i]:hover{background:#f0f6fa}.scroll{overflow:auto;max-height:420px}pre{white-space:pre-wrap;word-break:break-word;font:14px/1.6 "Times New Roman","KaiTi","楷体",serif}a{color:#086a81}summary{cursor:pointer}#empty{padding:16px;color:#66532d}.legend{font-size:14px}footer{font-size:14px;color:#536875}
</style><main><h1>区间套买卖点 · __TITLE__</h1>
<p class="muted">L1 定义交易结构，沿真实来源范围下钻 L0 寻找确认，高层线段标注方向背景。</p>
<div class="card"><div class="chips" id="stats"></div><p id="cutoff"></p><p>这是保存快照的识别报告。图上极值时间不等于当时可交易时间；确认结果不回填为历史成交。执行开关关闭。</p></div>
<div class="card"><h2>识别规则</h2><table><tr><th>类型</th><th>L1 条件</th><th>L0 定时与限制</th></tr>
<tr><td>一买 / 一卖</td><td>同一走势至少两个独立中枢，末段创新极值并背驰</td><td>尾部同向段背驰与反向后继确认；缺动量不确认</td></tr>
<tr><td>二买 / 二卖</td><td>真实一类点后首次反向离开、首次回试，不破一类极值</td><td>只接受首次回试，不能用三类或震荡点充当一类锚</td></tr>
<tr><td>三买 / 三卖</td><td>离开最近中枢后首次回试，整体严格位于 ZG 上 / ZD 下</td><td>边界接触不算三类；须有下钻确认</td></tr>
<tr><td>中枢震荡点</td><td>同一中枢上下沿的同向摆动衰减</td><td>单列 OSC；三类确认后停止沿用旧中枢</td></tr></table></div>
<div class="card"><h2>L1 价格与中枢</h2><svg id="plot" viewBox="0 0 1280 360" aria-label="L1价格走势"></svg><p class="legend">横轴为正式 L1 seg 局部编号。中枢矩形采用正式成员范围及 ZD/ZG；完整数值可在下方信号证据中查看。</p></div>
<div class="card"><h2>信号与待补证据</h2><label>状态 <select id="filter"><option value="">全部</option><option>candidate</option><option>confirmed</option><option>invalidated</option></select></label> <a href="signals.json">完整 JSON</a><div class="scroll"><table><thead><tr><th>类型</th><th>状态</th><th>L1锚点</th><th>极值价格</th><th>结构与方向条件</th><th>缺失证据</th></tr></thead><tbody id="rows"></tbody></table></div><div id="empty"></div></div>
<div class="card"><h2>选中信号的完整依据</h2><pre id="detail">点击信号行查看中枢、来源映射、L0证据、高层背景和失效条件。</pre></div>
<details class="card"><summary>输入诊断与策略配置</summary><pre id="diag"></pre></details>
<footer><p>本轮使用既有 V24 划分；没有重新划分中枢或投影发展中走势。24/52/18 MACD 为沿用项目参数的工程背驰判据，尚未证明收益表现。</p>
<p>理论参照：<a href="https://blog.sina.com.cn/s/blog_486e105c010008h4.html">第27课·背驰与区间套</a> · <a href="https://blog.sina.com.cn/s/blog_486e105c01000914.html">第35课·级别</a> · <a href="https://blog.sina.com.cn/s/blog_486e105c01000aqw.html">第53课·三类买卖点</a></p></footer></main>
<script id="data" type="application/json">__DATA__</script><script>
const d=JSON.parse(document.getElementById('data').textContent),r=d.result,ss=r.signals||[];
const el=id=>document.getElementById(id),txt=x=>typeof x==='string'?x:JSON.stringify(x),add=(tag,parent,value)=>{const n=document.createElement(tag);n.textContent=value;parent.appendChild(n);return n};
const labels={signal_count:'识别数量',confirmed_count:'已确认',candidate_count:'待证据',invalidated_count:'已失效',entry_eligible_count:'实际开仓放行',quality_blocked:'输入阻断'};for(const [k,label] of Object.entries(labels))if(k in (r.summary||{}))add('span',el('stats'),label+'：'+txt(r.summary[k])).className='chip';
el('cutoff').textContent='观测时间：'+(r.observed_at||r.delivery.generated_at)+'；行情截止：'+(r.source_cutoff||'未知')+'；方向策略：'+(r.policy?.direction_policy||r.direction_policy||'with_trend');
el('diag').textContent=JSON.stringify({policy:r.policy,diagnostics:r.diagnostics,delivery:r.delivery},null,2);
function anchor(s){return s.anchor||{}}function ai(s){return anchor(s).segment_idx??anchor(s).l1_segment_idx??s.segment_idx??s.l1_segment_idx}function ap(s){return anchor(s).price??anchor(s).p2??s.anchor_price??s.event_price}
function table(){el('rows').replaceChildren();const filter=el('filter').value;let n=0;ss.forEach((s,i)=>{if(filter&&s.status!==filter)return;n++;let tr=document.createElement('tr');tr.dataset.i=i;[s.kind,s.status,ai(s),ap(s),s.structure_policy_eligible?'满足（快照识别）':'未满足',txt(s.missing_evidence||[])].forEach(v=>add('td',tr,v??'—'));tr.onclick=()=>el('detail').textContent=JSON.stringify(s,null,2);el('rows').appendChild(tr)});el('empty').textContent=n?'':'没有满足当前筛选的信号。缺少结构或数据时，不补造买卖点。'}
el('filter').onchange=table;table();
const svg=el('plot'),ns='http://www.w3.org/2000/svg',segs=d.segments;
function shape(tag,attrs){const n=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);svg.appendChild(n);return n}
if(segs.length){const vals=segs.flatMap(s=>[s.p1,s.p2]),lo=Math.min(...vals),hi=Math.max(...vals),mn=Math.min(...segs.map(s=>s.idx))-1,mx=Math.max(...segs.map(s=>s.idx)),x=i=>65+(i-mn)/Math.max(1,mx-mn)*1170,y=p=>315-(p-lo)/Math.max(1e-9,hi-lo)*270;
for(let i=0;i<5;i++){let p=lo+(hi-lo)*i/4;shape('line',{x1:65,x2:1235,y1:y(p),y2:y(p),stroke:'#e1e7ec'});shape('text',{x:5,y:y(p)+4,fill:'#607381','font-size':12}).textContent=p.toFixed(2)}
for(const c of d.centers){const a=c.start_seg_idx,b=c.end_seg_idx;if(a==null||b==null)continue;shape('rect',{x:x(a-1),y:y(c.zg),width:Math.max(1,x(b)-x(a-1)),height:Math.max(1,y(c.zd)-y(c.zg)),fill:'#c9dbe7',opacity:.5,stroke:'#65879b'})}
for(const s of segs)shape('line',{x1:x(s.idx-1),y1:y(s.p1),x2:x(s.idx),y2:y(s.p2),stroke:s.p2>s.p1?'#b1493e':'#167866','stroke-width':1.8});
for(const s of ss){const i=ai(s),p=ap(s);if(i==null||!Number.isFinite(p))continue;const dot=shape('circle',{cx:x(i),cy:y(p),r:5,fill:s.side==='buy'?'#bb4c2f':'#176489',stroke:'white','stroke-width':1.5});dot.style.cursor='pointer';dot.onclick=()=>el('detail').textContent=JSON.stringify(s,null,2);const t=document.createElementNS(ns,'title');t.textContent=s.kind+' '+s.status;dot.appendChild(t)}
for(let i=0;i<=4;i++){const n=Math.round(mn+(mx-mn)*i/4);shape('text',{x:x(n),y:342,'text-anchor':'middle',fill:'#607381','font-size':12}).textContent=n}}
</script></html>'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument("--klines", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "var/nested_bsp_v1")
    parser.add_argument("--direction-policy", choices=["with_trend", "allow_reversal", "annotate_only"], default="with_trend")
    parser.add_argument("--observed-at", help="审阅观测时间；不将极值时间冒充历史可知时间")
    args = parser.parse_args()
    result = run(args.bundle, args.output, klines_path=args.klines,
                 direction_policy=args.direction_policy, observed_at=args.observed_at)
    print(json.dumps({"summary": result.get("summary"), "report": str((args.output / "report.html").resolve())}, ensure_ascii=False))


if __name__ == "__main__":
    main()
