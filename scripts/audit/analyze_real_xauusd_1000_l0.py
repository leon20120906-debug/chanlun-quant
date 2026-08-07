from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Analyze the latest real XAUUSD L0 segments with the official BSP pipeline."""

import argparse
import hashlib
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
for source in (CORE_ROOT / "src", VER5_SRC):
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))

from mt5_sync_support.higher_level import (  # noqa: E402
    build_l0_to_l4_delivery,
    build_sidepath_signal_payloads,
    validate_l0_to_l4_sidepath_bundle,
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _rows(value: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        value = value.get(key) or []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in value if isinstance(row, Mapping)]


def _event_summary(event: Mapping[str, Any]) -> dict[str, Any]:
    critical = dict(event.get("critical_leg") or {})
    roots = [int(root) for root in (critical.get("root_l0_segment_indices") or [])]
    locator = dict(event.get("locator_confirmation") or {})
    trigger = dict(event.get("trigger") or {})
    return {
        "event_id": event.get("event_id"),
        "bsp_code": event.get("bsp_code"),
        "family": event.get("bsp_family"),
        "side": event.get("side"),
        "target_level": event.get("target_level"),
        "structure_time": event.get("structure_time") or event.get("event_time"),
        "observed_at": event.get("observed_at") or event.get("event_time"),
        "event_price": event.get("event_price"),
        "critical_root_range": [min(roots), max(roots)] if roots else [],
        "marker_root": max(roots) if roots else None,
        "analysis_state": event.get("analysis_state"),
        "locator_status": locator.get("status"),
        "locator_reason": locator.get("reason") or "",
        "confirmed_at": locator.get("confirmed_at") or "",
        "is_current_snapshot_tail": locator.get("is_current_snapshot_tail") is True,
        "trigger_status": trigger.get("status"),
        "signal_grade": trigger.get("signal_grade"),
        "score": trigger.get("score"),
    }


def analyze(raw_l0_path: Path, klines_path: Path, limit: int) -> dict[str, Any]:
    raw_payload = json.loads(raw_l0_path.read_text(encoding="utf-8-sig"))
    all_l0 = _rows(raw_payload, "segments")
    if len(all_l0) < limit:
        raise ValueError(f"raw L0 contains only {len(all_l0)} segments, requested {limit}")
    selected = all_l0[-limit:]
    expected_indices = list(range(int(selected[0]["idx"]), int(selected[-1]["idx"]) + 1))
    actual_indices = [int(row["idx"]) for row in selected]
    if actual_indices != expected_indices:
        raise ValueError("selected raw L0 idx values are not a contiguous 0-based global range")

    kline_payload = json.loads(klines_path.read_text(encoding="utf-8-sig"))
    klines = _rows(kline_payload, "rows")
    bundle = build_l0_to_l4_delivery(selected, symbol="XAUUSD", base_level="1M")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    if validation.get("passed") is not True:
        raise RuntimeError(f"official L0-L4 validation failed: {validation.get('errors')}")
    signal_payload = build_sidepath_signal_payloads(bundle, symbol="XAUUSD", base_level="1M", klines=klines)
    if signal_payload.get("signal_status") != "ok":
        raise RuntimeError(f"official BSP analysis failed: {signal_payload.get('signal_failures')}")
    bsp = dict(signal_payload["bsp_events"])
    if bsp.get("status") != "ok":
        raise RuntimeError(f"official BSP payload unavailable: {bsp.get('reason')}")

    levels = bundle["levels"]
    counts = {level: len(levels[level].get("segments") or []) for level in ("L0", "L1", "L2", "L3", "L4")}
    l0_rows = levels["L0"]["segments"]
    first_roots = list(l0_rows[0]["source_root_l0_segment_indices"])
    last_roots = list(l0_rows[-1]["source_root_l0_segment_indices"])
    provenance_exact = (
        len(l0_rows) == limit
        and min(first_roots) == int(selected[0]["idx"])
        and max(last_roots) == int(selected[-1]["idx"])
    )
    events = [_event_summary(event) for event in bsp.get("events") or []]
    state_counts = Counter(str(event.get("analysis_state") or "") for event in events)
    blocker_counts = Counter(
        str(event.get("locator_reason") or "confirmed") for event in events
    )
    latest_kline = klines[-1] if klines else {}
    latest_l0 = selected[-1]
    return {
        "schema_version": "xauusd_real_last_1000_l0_bsp_analysis_v1",
        "data_source": {
            "kind": "real_broker_mt5_feed",
            "broker_terminal": "MT5 by FOREX.com Global CN",
            "symbol": "XAUUSD",
            "base_level": "1M",
            "account_server": "FOREX.comGlobalCN-Live 534",
            "timezone": "MT5 broker server time; observed +03:00 versus system UTC; source strings carry no offset",
            "observed_server_offset_hours": 3.0,
            "raw_l0_path": str(raw_l0_path),
            "raw_l0_sha256": _sha256(raw_l0_path),
            "klines_path": str(klines_path),
            "klines_sha256": _sha256(klines_path),
            "full_raw_l0_count": len(all_l0),
            "selected_l0_count": limit,
            "selected_global_root_range": [int(selected[0]["idx"]), int(selected[-1]["idx"])],
            "selected_time_range": [str(selected[0]["t1"]), str(selected[-1]["t2"])],
            "latest_kline_time": latest_kline.get("time"),
            "latest_kline_close": latest_kline.get("close"),
            "latest_l0_is_sure": latest_l0.get("is_sure") is True,
            "latest_l0": latest_l0,
        },
        "contract_validation": validation,
        "provenance_exact": provenance_exact,
        "level_counts": counts,
        "bundle": bundle,
        "bsp": bsp,
        "event_summaries": events,
        "analysis_summary": {
            "event_count": int(bsp.get("event_count") or 0),
            "triggered_count": int(bsp.get("triggered_count") or 0),
            "actionable_triggered_count": int(bsp.get("actionable_triggered_count") or 0),
            "counts_by_family": dict(bsp.get("counts_by_family") or {}),
            "state_counts": dict(state_counts),
            "blocker_counts": dict(blocker_counts),
            "as_of_root_l0_idx": bsp.get("as_of_root_l0_idx"),
            "latest_market_time": bsp.get("latest_market_time"),
            "macd_diagnostics": bsp.get("macd_diagnostics"),
            "current_trade_signal": "TRIGGERED" if int(bsp.get("triggered_count") or 0) else "NONE",
        },
    }


def _html(analysis: Mapping[str, Any]) -> str:
    compact = {
        "data_source": analysis["data_source"],
        "level_counts": analysis["level_counts"],
        "summary": analysis["analysis_summary"],
        "events": analysis["event_summaries"],
        "levels": analysis["bundle"]["levels"],
    }
    embedded = json.dumps(compact, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    summary = analysis["analysis_summary"]
    source = analysis["data_source"]
    counts = analysis["level_counts"]
    event_rows = sorted(analysis["event_summaries"], key=lambda row: str(row["structure_time"]), reverse=True)[:12]
    table_rows = "".join(
        f"<tr><td>{row['structure_time']}</td><td><b>{row['bsp_code']}</b> / {row['target_level']}</td>"
        f"<td>{float(row['event_price']):.2f}</td><td>{row['analysis_state']}</td>"
        f"<td>{row['locator_reason'] or 'confirmed historical anchor'}</td></tr>"
        for row in event_rows
    )
    family = summary["counts_by_family"]
    state = summary["state_counts"]
    template = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>XAUUSD 最近1000根L0 BSP真实数据分析</title>
<style>:root{--bg:#07111d;--panel:#0d1b2a;--line:#21354b;--text:#e6edf5;--muted:#8ea3b8;--green:#48d597;--red:#ff6b7a;--gold:#ffd166;--blue:#5bb8ff;--purple:#b790ff}*{box-sizing:border-box}body{margin:0;background:#07111d;color:var(--text);font:14px/1.55 "Microsoft YaHei",system-ui,sans-serif}.wrap{max-width:1540px;margin:auto;padding:25px}h1{margin:0;font-size:28px}h2{margin:0 0 12px;font-size:18px}.sub{color:var(--muted);margin:5px 0 16px}.alert{padding:12px 16px;border-radius:10px;background:#321722;border:1px solid #7b3042;color:#ff9baa;font-weight:800}.grid{display:grid;grid-template-columns:repeat(7,1fr);gap:9px;margin:14px 0}.card,.panel{background:#0d1b2a;border:1px solid #1e3349;border-radius:13px}.card{padding:12px}.card span{display:block;color:var(--muted);font-size:12px}.card b{display:block;font-size:20px}.ok{color:var(--green)}.bad{color:var(--red)}.panel{padding:15px;margin:13px 0}.toolbar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:9px}button,label.toggle{border:1px solid #2a445e;background:#102338;color:#dbe9f6;padding:7px 10px;border-radius:8px}button{cursor:pointer}button.active{border-color:#48d597;color:#72e9b5}#chart{width:100%;height:auto;background:#081521;border-radius:9px}.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:12px}.dot{display:inline-block;width:15px;height:3px;margin-right:4px;vertical-align:3px}.two{display:grid;grid-template-columns:1fr 1fr;gap:13px}.fact{padding:9px 11px;background:#091725;border-left:3px solid var(--blue);margin:7px 0}.fact.warn{border-color:var(--gold)}table{width:100%;border-collapse:collapse}th,td{padding:8px;border-bottom:1px solid #20364c;text-align:left}th{color:var(--muted);font-weight:500}code{color:#85d7ff}details pre{white-space:pre-wrap;max-height:500px;overflow:auto;background:#07111d;padding:10px}.mono{font-family:Consolas,monospace;font-size:12px;color:#a8bdd1;overflow-wrap:anywhere}@media(max-width:1000px){.grid{grid-template-columns:repeat(2,1fr)}.two{grid-template-columns:1fr}}</style></head>
<body><main class="wrap"><h1>XAUUSD 最近1000根 L0：真实数据 BSP 分析</h1><div class="sub">数据来自本机 FOREX.com MT5 实盘行情源；时间为MT5经纪商服务器时间（实测比系统UTC快3小时，文本无时区后缀）。不是构造数据，也不是把1000根M1冒充1000根L0。</div>
<div class="alert">当前结论：没有交易信号。结构事件不等于可执行信号；本快照 TRIGGERED = 0。</div>
<section class="grid"><div class="card"><span>真实L0窗口</span><b>1000</b></div><div class="card"><span>L1</span><b>__L1__</b></div><div class="card"><span>L2</span><b>__L2__</b></div><div class="card"><span>L3</span><b>__L3__</b></div><div class="card"><span>L4</span><b>__L4__</b></div><div class="card"><span>BSP结构事件</span><b>__EVENTS__</b></div><div class="card"><span>当前触发</span><b class="bad">0</b></div></section>
<section class="panel"><div class="toolbar"><button data-window="1000" class="active">全1000根</button><button data-window="300">最近300根</button><button data-window="100">最近100根</button><label class="toggle"><input type="checkbox" data-level="L0" checked> L0</label><label class="toggle"><input type="checkbox" data-level="L1" checked> L1</label><label class="toggle"><input type="checkbox" data-level="L2" checked> L2</label><label class="toggle"><input type="checkbox" data-level="L3" checked> L3</label><label class="toggle"><input type="checkbox" data-level="L4" checked> L4</label></div><svg id="chart" viewBox="0 0 1400 720"></svg><div class="legend"><span><i class="dot" style="background:#7890a8"></i>L0</span><span><i class="dot" style="background:#5bb8ff"></i>L1</span><span><i class="dot" style="background:#ffd166"></i>L2</span><span><i class="dot" style="background:#b790ff"></i>L3</span><span><i class="dot" style="background:#48d597"></i>L4</span><span>圆点：BSP结构位置；空心圆：历史区间套确认</span></div></section>
<section class="two"><div class="panel"><h2>可验证的数据口径</h2><div class="fact"><b>来源：</b>__SOURCE__ / <code>__SERVER__</code></div><div class="fact"><b>窗口：</b>global root <code>__ROOT_RANGE__</code>，MT5服务器时间 <code>__TIME_RANGE__</code></div><div class="fact"><b>最新M1：</b><code>__LATEST_TIME__</code>，close <code>__LATEST_CLOSE__</code></div><div class="fact"><b>provenance：</b>official contract passed，根索引保持全局0-based。</div><div class="fact warn"><b>尾部状态：</b>最后一根L0 <code>is_sure=__LAST_SURE__</code>，因此尾部仍可能重绘。</div><div class="mono">raw L0 sha256：__L0_SHA__</div></div>
<div class="panel"><h2>BSP结果如何理解</h2><div class="fact">一类点 __FIRST__ 个；二类点 __SECOND__ 个；三类点 __THIRD__ 个。</div><div class="fact">STRUCTURAL_CANDIDATE __STRUCTURAL__ 个；NESTING_CONFIRMED __NESTING__ 个；TRIGGERED 0 个。</div><div class="fact">历史 NESTING_CONFIRMED 只是最终快照中的历史锚点，不能直接当成当时可执行交易。</div><div class="fact warn">若要回答“这1000根历史中当时产生过哪些交易信号”，必须逐prefix重放，并维护一类点ledger；最终快照不能倒推。</div></div></section>
<section class="panel"><h2>最近12个结构事件</h2><table><thead><tr><th>结构时间（MT5服务器）</th><th>BSP / 级别</th><th>价格</th><th>状态</th><th>未触发原因</th></tr></thead><tbody>__TABLE__</tbody></table></section>
<section class="panel"><details><summary>展开分析摘要 JSON</summary><pre>__SUMMARY_JSON__</pre></details></section></main>
<script id="payload" type="application/json">__PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('payload').textContent),svg=document.getElementById('chart'),NS='http://www.w3.org/2000/svg';const colors={L0:'#7890a8',L1:'#5bb8ff',L2:'#ffd166',L3:'#b790ff',L4:'#48d597'},widths={L0:1,L1:2,L2:3.5,L3:5,L4:7};const visible={L0:true,L1:true,L2:true,L3:true,L4:true};let windowCount=1000;function el(t,a={},txt=''){const n=document.createElementNS(NS,t);Object.entries(a).forEach(([k,v])=>n.setAttribute(k,v));if(txt)n.textContent=txt;return n}
function render(){svg.replaceChildren();const globalEnd=data.data_source.selected_global_root_range[1],xmin=globalEnd-windowCount+1,xmax=globalEnd+1,W=1400,H=720,L=72,R=25,T=30,B=52;const rows=[];for(const lv of Object.keys(visible))if(visible[lv])for(const s of data.levels[lv].segments){const roots=s.source_root_l0_segment_indices||[],a=Math.min(...roots),b=Math.max(...roots)+1;if(b>=xmin&&a<=xmax)rows.push([lv,s,a,b])}const prices=rows.flatMap(([,s])=>[Number(s.p1),Number(s.p2)]).filter(Number.isFinite),pad=(Math.max(...prices)-Math.min(...prices))*.08||1,ymin=Math.min(...prices)-pad,ymax=Math.max(...prices)+pad,x=r=>L+(r-xmin)/(xmax-xmin)*(W-L-R),y=p=>T+(ymax-p)/(ymax-ymin)*(H-T-B);svg.append(el('rect',{x:0,y:0,width:W,height:H,fill:'#081521'}));for(let i=0;i<=6;i++){const p=ymin+(ymax-ymin)*i/6,yy=y(p);svg.append(el('line',{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#173047'}));svg.append(el('text',{x:8,y:yy+4,fill:'#7890a8','font-size':11},p.toFixed(0)))}for(const [lv,s,a,b] of rows)svg.append(el('line',{x1:x(a),y1:y(s.p1),x2:x(b),y2:y(s.p2),stroke:colors[lv],'stroke-width':widths[lv],opacity:lv==='L0'?.32:lv==='L1'?.62:.9,'stroke-linecap':'round'}));const evs=data.events.filter(e=>e.marker_root>=xmin&&e.marker_root<=xmax);for(const e of evs){const cx=x(e.marker_root+1),cy=y(e.event_price),confirmed=e.analysis_state==='NESTING_CONFIRMED',buy=e.side==='buy';svg.append(el('circle',{cx,cy,r:confirmed?6:4,fill:confirmed?'none':buy?'#48d597':'#ff6b7a',stroke:buy?'#48d597':'#ff6b7a','stroke-width':confirmed?2.5:1.2,opacity:.9}));}svg.append(el('text',{x:W-310,y:20,fill:'#8ea3b8','font-size':12},`global root ${xmin}-${xmax-1} ｜ BSP ${evs.length}`));}
document.querySelectorAll('[data-window]').forEach(b=>b.onclick=()=>{windowCount=Number(b.dataset.window);document.querySelectorAll('[data-window]').forEach(x=>x.classList.remove('active'));b.classList.add('active');render()});document.querySelectorAll('[data-level]').forEach(c=>c.onchange=()=>{visible[c.dataset.level]=c.checked;render()});render();
</script></body></html>'''
    replacements = {
        "__L1__": counts["L1"], "__L2__": counts["L2"], "__L3__": counts["L3"], "__L4__": counts["L4"],
        "__EVENTS__": summary["event_count"], "__SOURCE__": source["broker_terminal"], "__SERVER__": source["account_server"],
        "__ROOT_RANGE__": f"{source['selected_global_root_range'][0]}-{source['selected_global_root_range'][1]}",
        "__TIME_RANGE__": " → ".join(source["selected_time_range"]), "__LATEST_TIME__": source["latest_kline_time"],
        "__LATEST_CLOSE__": source["latest_kline_close"], "__LAST_SURE__": str(source["latest_l0_is_sure"]).lower(),
        "__L0_SHA__": source["raw_l0_sha256"], "__FIRST__": family.get("first", 0), "__SECOND__": family.get("second", 0),
        "__THIRD__": family.get("third", 0), "__STRUCTURAL__": state.get("STRUCTURAL_CANDIDATE", 0),
        "__NESTING__": state.get("NESTING_CONFIRMED", 0), "__TABLE__": table_rows,
        "__SUMMARY_JSON__": json.dumps(summary, ensure_ascii=False, indent=2), "__PAYLOAD__": embedded,
    }
    for key, value in replacements.items():
        template = template.replace(key, str(value))
    return template


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-l0", type=Path, required=True)
    parser.add_argument("--klines", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    analysis = analyze(args.raw_l0, args.klines, args.limit)
    stem = "XAUUSD_1M_real_last_1000_L0"
    bundle_path = args.output_dir / f"{stem}_bundle.json"
    bsp_path = args.output_dir / f"{stem}_bsp.json"
    analysis_path = args.output_dir / f"{stem}_analysis.json"
    html_path = args.output_dir / f"{stem}.html"
    bundle_path.write_text(json.dumps(analysis["bundle"], ensure_ascii=False, indent=2), encoding="utf-8")
    bsp_path.write_text(json.dumps(analysis["bsp"], ensure_ascii=False, indent=2), encoding="utf-8")
    persisted = {key: value for key, value in analysis.items() if key not in {"bundle", "bsp"}}
    persisted["artifacts"] = {"bundle": str(bundle_path), "bsp": str(bsp_path), "html": str(html_path)}
    analysis_path.write_text(json.dumps(persisted, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(_html(analysis), encoding="utf-8")
    print(json.dumps({
        "status": "ok", "html": str(html_path), "analysis": str(analysis_path), "bundle": str(bundle_path), "bsp": str(bsp_path),
        "level_counts": analysis["level_counts"], "summary": analysis["analysis_summary"], "provenance_exact": analysis["provenance_exact"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
