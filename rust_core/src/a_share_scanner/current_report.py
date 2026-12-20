"""Render the current-only A-share L0 buy report without re-evaluating signals."""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence


ALLOWED_BSP_CODES = frozenset({"1B", "2B", "3B", "2B+3B"})
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FORBIDDEN_FLAGS = (
    "prediction", "is_prediction", "prediction_status", "near_confirmation",
    "historical", "is_historical", "historical_bsp", "history_event",
)
_CHART_LIMITS = {"legs": 240, "centers": 80, "strokes": 500, "bars": 20000, "pen_centers": 240}


def _text(value: Any, *, field: str, required: bool = True, limit: int = 160) -> str:
    if value is None:
        if required:
            raise ValueError(f"missing_{field}")
        return ""
    result = str(value).strip()
    if required and not result:
        raise ValueError(f"empty_{field}")
    if len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"invalid_{field}")
    return result


def _number(value: Any, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"invalid_{field}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"invalid_{field}")
    return result


def _count(payload: Mapping[str, Any], key: str) -> int:
    value = payload.get(key, 0)
    if type(value) is not int or value < 0:
        raise ValueError(f"invalid_{key}")
    return value


def _compact_number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _short_time(value: str) -> str:
    match = re.search(r"(\d{2}:\d{2})(?::\d{2})?\s*$", value)
    return match.group(1) if match else value


def _chart_rows(raw_chart: Mapping[str, Any], item_no: int) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
    specs = {
        "legs": (("idx", "t1", "t2", "p1", "p2", "low", "high", "is_sure"), ("p1", "p2", "low", "high")),
        "pen_centers": (("t1", "t2", "zd", "zg"), ("zd", "zg")),
        "centers": (("start_seg_idx", "end_seg_idx", "zd", "zg"), ("zd", "zg")),
        "strokes": (("idx", "t1", "t2", "p1", "p2"), ("p1", "p2")),
        "bars": (("time", "open", "high", "low", "close"), ("open", "high", "low", "close")),
    }
    normalized: dict[str, list[dict[str, Any]]] = {}
    totals: dict[str, int] = {}
    for group, (fields, numeric_fields) in specs.items():
        rows = raw_chart.get(group, [] if group == "pen_centers" else None)
        if not isinstance(rows, list):
            raise ValueError(f"recommendation_{item_no}_invalid_chart_{group}")
        if group not in {"centers", "pen_centers"} and not rows:
            raise ValueError(f"recommendation_{item_no}_empty_chart_{group}")
        totals[group] = len(rows)
        kept = rows[-_CHART_LIMITS[group]:]
        clean_rows = []
        for row_no, raw in enumerate(kept):
            if not isinstance(raw, Mapping):
                raise ValueError(f"recommendation_{item_no}_invalid_{group}_{row_no}")
            clean: dict[str, Any] = {}
            for field in fields:
                if field in numeric_fields:
                    clean[field] = _number(raw.get(field), field=f"chart_{group}_{field}")
                elif field == "is_sure":
                    if type(raw.get(field)) is not bool:
                        raise ValueError(f"invalid_chart_{group}_{field}")
                    clean[field] = raw[field]
                elif field.endswith("idx") or field == "idx":
                    if type(raw.get(field)) is not int:
                        raise ValueError(f"invalid_chart_{group}_{field}")
                    clean[field] = raw[field]
                else:
                    clean[field] = _text(raw.get(field), field=f"chart_{group}_{field}", limit=64)
            clean_rows.append(clean)
        normalized[group] = clean_rows
    return normalized, totals


def _normalize(payload: Mapping[str, Any], trade_date: str) -> tuple[list[dict[str, Any]], dict[str, int | str]]:
    if not isinstance(payload, Mapping):
        raise TypeError("payload_must_be_mapping")
    if not _DATE_RE.fullmatch(trade_date):
        raise ValueError("trade_date_must_be_ISO_date")
    if payload.get("base_level") != "5M" or payload.get("target_level") != "L0":
        raise ValueError("current_report_requires_5M_L0")
    if payload.get("historical_bsp_scan") is not False:
        raise ValueError("historical_scan_must_be_disabled")

    expected_bar_time = _text(payload.get("expected_bar_time"), field="expected_bar_time", limit=64)
    if not expected_bar_time.startswith(trade_date):
        raise ValueError("trade_date_expected_bar_mismatch")
    counts: dict[str, int | str] = {
        "expected_bar_time": expected_bar_time,
        "symbol_count": _count(payload, "symbol_count"),
        "success_count": _count(payload, "success_count"),
        "failure_count": _count(payload, "failure_count"),
        "earlier_bar_count": _count(payload, "earlier_bar_count"),
        "no_signal_count": _count(payload, "no_signal_count"),
    }
    if counts["success_count"] + counts["failure_count"] != counts["symbol_count"]:
        raise ValueError("coverage_counts_mismatch")
    raw_items = payload.get("recommendations")
    if not isinstance(raw_items, list):
        raise ValueError("recommendations_must_be_list")

    result_names: dict[str, str] = {}
    raw_results = payload.get("results")
    if isinstance(raw_results, list):
        for result in raw_results:
            if isinstance(result, Mapping) and result.get("symbol") and result.get("name"):
                symbol = _text(result.get("symbol"), field="result_symbol", limit=32)
                result_names[symbol] = _text(result.get("name"), field="result_name", limit=80)

    items: list[dict[str, Any]] = []
    identities: set[tuple[str, str, str, str]] = set()
    for item_no, raw in enumerate(raw_items, 1):
        if not isinstance(raw, Mapping):
            raise ValueError(f"recommendation_{item_no}_must_be_mapping")
        if raw.get("side") != "buy":
            raise ValueError(f"recommendation_{item_no}_not_buy")
        code = _text(raw.get("bsp_code"), field=f"recommendation_{item_no}_bsp_code", limit=8)
        if code not in ALLOWED_BSP_CODES:
            raise ValueError(f"recommendation_{item_no}_unsupported_bsp_code")
        if raw.get("target_level") != "L0":
            raise ValueError(f"recommendation_{item_no}_not_L0")
        for field in _FORBIDDEN_FLAGS:
            value = raw.get(field)
            if value not in (None, False, "", [], {}):
                raise ValueError(f"recommendation_{item_no}_forbidden_{field}")

        symbol = _text(raw.get("symbol"), field=f"recommendation_{item_no}_symbol", limit=32)
        name = _text(raw.get("name"), field=f"recommendation_{item_no}_name", required=False, limit=80)
        if not name:
            name = result_names.get(symbol, "")
        confirmation_time = _text(
            raw.get("confirmation_time"), field=f"recommendation_{item_no}_confirmation_time", limit=64,
        )
        if not confirmation_time.startswith(trade_date):
            raise ValueError(f"recommendation_{item_no}_confirmation_date_mismatch")
        price = _number(raw.get("price"), field=f"recommendation_{item_no}_price")
        current_price = _number(raw.get("current_price"), field=f"recommendation_{item_no}_current_price")
        chart = raw.get("chart")
        if not isinstance(chart, Mapping):
            raise ValueError(f"recommendation_{item_no}_chart_required")
        clean_chart, chart_totals = _chart_rows(chart, item_no)
        identity = (symbol, code, confirmation_time, _compact_number(price))
        if identity in identities:
            raise ValueError(f"recommendation_{item_no}_duplicate")
        identities.add(identity)
        items.append({
            "symbol": symbol,
            "name": name,
            "bsp_code": code,
            "confirmation_time": confirmation_time,
            "fractal_time": _text(
                raw.get("fractal_time"), field=f"recommendation_{item_no}_fractal_time",
                required=False, limit=64,
            ),
            "price": price,
            "current_price": current_price,
            "chart": clean_chart,
            "chart_totals": chart_totals,
        })
    return items, counts


def _selection_id(items: Sequence[Mapping[str, Any]], trade_date: str) -> str:
    identity = [{
        "symbol": item["symbol"], "bsp_code": item["bsp_code"],
        "confirmation_time": item["confirmation_time"], "price": item["price"],
    } for item in items]
    raw = json.dumps({"trade_date": trade_date, "items": identity}, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _body(items: Sequence[Mapping[str, Any]], counts: Mapping[str, int | str], trade_date: str,
          selection_id: str) -> str:
    lines = [
        "A股 5分钟 L0 当下确认买点",
        f"日期 {trade_date}　收盘 {_short_time(str(counts['expected_bar_time']))}",
        (f"覆盖 {counts['success_count']}/{counts['symbol_count']}　失败 {counts['failure_count']}　"
         f"较早数据 {counts['earlier_bar_count']}"),
        f"本轮名单 {len(items)} 只　编号 {selection_id}",
        "",
    ]
    if not items:
        lines.extend(["当日本轮没有符合条件的确认买点。", "", "本日图册同步保留空名单。"])
    else:
        for number, item in enumerate(items, 1):
            label = html.escape(f"{item['symbol']} {item['name']}".strip(), quote=False)
            lines.append(
                f"{number}. {label}　{item['bsp_code']}　确认 {_short_time(item['confirmation_time'])}　"
                f"位置 {_compact_number(item['price'])}　收盘 {_compact_number(item['current_price'])}"
            )
        lines.extend(["", "同编号 HTML 图册可展开查看整体 L0 与末段内部 5分钟图。"])
    return "\n".join(lines)


def _safe_json(value: Any) -> str:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            .replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _html(items: Sequence[Mapping[str, Any]], counts: Mapping[str, int | str], trade_date: str,
          selection_id: str) -> str:
    h = lambda value: html.escape(str(value), quote=True)
    options = "".join(
        f'<option value="stock-{number}">{h(item["symbol"])} {h(item["name"])} · {h(item["bsp_code"])}</option>'
        for number, item in enumerate(items, 1)
    )
    cards = []
    for number, item in enumerate(items, 1):
        name = f" {h(item['name'])}" if item["name"] else ""
        totals = item["chart_totals"]
        display_note = " · ".join(
            f"{label} {min(totals[key], _CHART_LIMITS[key])}/{totals[key]}"
            for key, label in (("legs", "走势"), ("centers", "中枢"), ("strokes", "笔"), ("bars", "K线"))
        )
        cards.append(f"""
<details class="stock-card" id="stock-{number}" {'open' if number == 1 else ''}>
  <summary><span class="rank">{number:02d}</span><span><b>{h(item['symbol'])}{name}</b><small>{h(item['bsp_code'])} · 确认 {h(_short_time(item['confirmation_time']))}</small></span><span class="quote">{h(_compact_number(item['current_price']))}</span></summary>
  <div class="stock-body">
    <div class="facts"><span>位置 <b>{h(_compact_number(item['price']))}</b></span><span>收盘 <b>{h(_compact_number(item['current_price']))}</b></span><span>分型 <b>{h(_short_time(item['fractal_time']) or '—')}</b></span></div>
    <div class="chart-grid">
      <figure><figcaption>整体 L0 结构 <em>虚线为生成中，红点为定位价</em></figcaption><svg class="l0-chart" data-item="{number-1}" role="img" aria-label="{h(item['symbol'])} 整体 L0 结构"></svg></figure>
      <figure><figcaption>末段内部 5分钟 K线与笔 <em>蓝线为笔，金框为笔中枢</em></figcaption><svg class="inner-chart" data-item="{number-1}" role="img" aria-label="{h(item['symbol'])} 末段内部图"></svg></figure>
    </div>
    <p class="source-note">{h(display_note)}。图中只标本次确认的位置。</p>
  </div>
</details>""")
    empty = "" if items else """
<section class="empty"><div class="empty-mark">○</div><h2>当日本轮没有符合条件的确认买点</h2><p>本次未选出股票。未完成分析的股票不参与判断。</p></section>"""
    data = [{"chart": item["chart"], "bsp_code": item["bsp_code"]} for item in items]
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股 5分钟 L0 当下确认买点 · {h(trade_date)}</title>
<style>
:root{{--paper:#f2efe6;--ink:#17231d;--muted:#627067;--rule:#c8c4b9;--red:#bd3b2a;--green:#08746a;--gold:#d6a526;--panel:#fcfaf4}}
*{{box-sizing:border-box}}html{{scroll-behavior:smooth}}body{{margin:0;background:var(--paper);color:var(--ink);font-family:KaiTi,"STKaiti",serif}}
body:before{{content:"";position:fixed;inset:0;pointer-events:none;opacity:.35;background-image:repeating-linear-gradient(0deg,transparent 0 27px,rgba(23,35,29,.035) 28px)}}
.latin,.quote,svg text{{font-family:"Times New Roman",KaiTi,serif}}main{{position:relative;max-width:1280px;margin:auto;padding:42px 28px 80px}}
.masthead{{border-top:8px solid var(--ink);border-bottom:1px solid var(--ink);padding:18px 0 20px;display:grid;grid-template-columns:1fr auto;gap:24px;align-items:end}}
.eyebrow{{font:700 12px "Times New Roman",serif;letter-spacing:.18em;text-transform:uppercase;color:var(--red)}}h1{{font-size:clamp(30px,5vw,64px);line-height:.94;margin:10px 0 0;font-weight:500}}
.date{{text-align:right;font:700 19px "Times New Roman",serif}}.date small{{display:block;font:14px KaiTi,serif;color:var(--muted);margin-top:6px}}
.metrics{{display:grid;grid-template-columns:repeat(4,1fr);border-bottom:1px solid var(--ink)}}.metric{{padding:18px 12px;border-right:1px solid var(--rule)}}.metric:last-child{{border:0}}.metric b{{font:700 28px "Times New Roman",serif;display:block}}.metric span{{color:var(--muted);font-size:14px}}
.toolbar{{position:sticky;top:0;z-index:5;margin:24px 0 16px;padding:10px 12px;background:rgba(242,239,230,.94);backdrop-filter:blur(9px);border:1px solid var(--rule);display:flex;gap:10px;align-items:center}}
.toolbar label{{font-size:14px;color:var(--muted)}}select{{min-width:250px;max-width:100%;padding:8px 32px 8px 10px;border:1px solid var(--ink);background:var(--panel);font:16px KaiTi,serif}}
.identity{{margin-left:auto;font:12px "Times New Roman",serif;color:var(--muted)}}.stock-card{{background:var(--panel);border-top:1px solid var(--ink);margin-top:10px}}
.stock-card summary{{list-style:none;cursor:pointer;display:grid;grid-template-columns:52px 1fr auto;gap:15px;align-items:center;padding:15px 12px}}.stock-card summary::-webkit-details-marker{{display:none}}
.rank{{font:italic 26px "Times New Roman",serif;color:var(--red)}}summary b{{font-size:20px}}summary small{{display:block;color:var(--muted);margin-top:3px}}.quote{{font-size:24px;font-weight:700}}
.stock-card[open] summary{{border-bottom:1px solid var(--rule)}}.stock-body{{padding:16px 12px 22px}}.facts{{display:flex;flex-wrap:wrap;gap:8px 24px;margin-bottom:14px;color:var(--muted)}}.facts b{{color:var(--ink);font-family:"Times New Roman",serif}}
.chart-grid{{display:grid;grid-template-columns:1.15fr 1fr;gap:12px}}figure{{margin:0;border:1px solid var(--rule);background:#fffdf7}}figcaption{{padding:10px 12px;border-bottom:1px solid var(--rule);font-weight:700}}figcaption em{{float:right;color:var(--muted);font-weight:400;font-style:normal;font-size:13px}}svg{{display:block;width:100%;height:330px}}
.source-note{{margin:10px 0 0;font-size:13px;color:var(--muted)}}.empty{{margin-top:30px;padding:60px 20px;text-align:center;border:1px solid var(--rule);background:var(--panel)}}.empty-mark{{font:72px "Times New Roman";color:var(--green)}}.empty h2{{font-size:24px;font-weight:500}}
.foot{{margin-top:32px;padding-top:12px;border-top:1px solid var(--ink);font-size:13px;color:var(--muted)}}
@media(max-width:800px){{main{{padding:22px 12px 50px}}.masthead{{grid-template-columns:1fr}}.date{{text-align:left}}.metrics{{grid-template-columns:1fr 1fr}}.metric:nth-child(2){{border-right:0}}.chart-grid{{grid-template-columns:1fr}}svg{{height:270px}}.identity{{display:none}}}}
@media(prefers-reduced-motion:reduce){{html{{scroll-behavior:auto}}}}
</style></head><body><main>
<header class="masthead"><div><div class="eyebrow">Current L0 / 5 Minute</div><h1>A股当下确认买点</h1></div><div class="date">{h(trade_date)}<small>收盘时点 {h(_short_time(str(counts['expected_bar_time'])))}</small></div></header>
<section class="metrics"><div class="metric"><b>{counts['success_count']}/{counts['symbol_count']}</b><span>完成覆盖</span></div><div class="metric"><b>{counts['failure_count']}</b><span>失败</span></div><div class="metric"><b>{counts['earlier_bar_count']}</b><span>较早数据</span></div><div class="metric"><b>{len(items)}</b><span>确认名单</span></div></section>
<nav class="toolbar" aria-label="名单定位"><label for="stock-select">快速定位</label><select id="stock-select" {'disabled' if not items else ''}><option value="">选择股票</option>{options}</select><span class="identity">LIST {h(selection_id)}</span></nav>
{empty}{''.join(cards)}
<footer class="foot">本页只展示同次输入的确认名单与结构图。名单编号 <span class="latin">{h(selection_id)}</span>。</footer>
</main><script id="report-data" type="application/json">{_safe_json(data)}</script>
<script>
(()=>{{
const D=JSON.parse(document.getElementById('report-data').textContent),NS='http://www.w3.org/2000/svg';
const node=(tag,attrs={{}},text='')=>{{const n=document.createElementNS(NS,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,String(v)));if(text)n.textContent=text;return n}};
const frame=svg=>{{svg.replaceChildren();svg.setAttribute('viewBox','0 0 760 330');svg.append(node('rect',{{x:0,y:0,width:760,height:330,fill:'#fffdf7'}}));for(let y=45;y<300;y+=52)svg.append(node('line',{{x1:42,y1:y,x2:740,y2:y,stroke:'#dedbd1','stroke-width':1}}))}};
const scale=(values,n)=>{{let lo=Math.min(...values),hi=Math.max(...values);if(lo===hi){{lo-=1;hi+=1}}const x=i=>42+(698*(n<2?0.5:i/(n-1))),y=v=>292-(v-lo)/(hi-lo)*246;return{{x,y,lo,hi}}}};
const label=(svg,s)=>{{svg.append(node('text',{{x:44,y:22,fill:'#627067','font-size':13}},s))}};
function box(svg,S,a,b,c) {{
  if (a===undefined||b===undefined) return;
  svg.append(node("rect",{{x:S.x(a),y:S.y(c.zg),width:Math.max(2,S.x(b)-S.x(a)),height:Math.max(2,S.y(c.zd)-S.y(c.zg)),fill:"rgba(214,165,38,.18)",stroke:"#bf8e22","stroke-width":1.4}}));
}}
function l0(svg,item) {{
  frame(svg);
  const legs=item.chart.legs, pts=[legs[0].p1,...legs.map(l=>l.p2)];
  const S=scale(pts,pts.length), starts=new Map(legs.map((l,i)=>[l.idx,i]));
  for (const c of item.chart.centers) {{
    const end=starts.get(c.end_seg_idx);
    if(end!==undefined)box(svg,S,starts.get(c.start_seg_idx),end+1,c);
  }}
  legs.forEach((l,i)=>svg.append(node("line",{{x1:S.x(i),x2:S.x(i+1),y1:S.y(l.p1),y2:S.y(l.p2),
    stroke:i===legs.length-1?"#bd3b2a":"#17231d","stroke-width":i===legs.length-1?3.8:2.5,
    "stroke-dasharray":l.is_sure?"none":"6 4"}})));
  svg.append(node("circle",{{cx:S.x(pts.length-1),cy:S.y(pts.at(-1)),r:6,fill:"#bd3b2a",stroke:"#fff","stroke-width":2}}));
  label(svg,"L0 · "+item.bsp_code+" · 末段位置 "+pts.at(-1));
}}
function inner(svg,item) {{
  frame(svg);
  const bars=item.chart.bars,strokes=item.chart.strokes;
  const vals=bars.flatMap(b=>[b.low,b.high]), S=scale(vals,bars.length);
  const pos=new Map(bars.map((b,i)=>[b.time,i])), w=Math.max(0.6,Math.min(7,470/bars.length));
  for(const c of item.chart.pen_centers)box(svg,S,pos.get(c.t1),pos.get(c.t2),c);
  bars.forEach((b,i)=>{{
    const x=S.x(i),color=b.close>=b.open?"#bd3b2a":"#08746a";
    svg.append(node("line",{{x1:x,y1:S.y(b.high),x2:x,y2:S.y(b.low),stroke:color,"stroke-width":1}}));
    svg.append(node("rect",{{x:x-w/2,y:Math.min(S.y(b.open),S.y(b.close)),width:w,height:Math.max(1,Math.abs(S.y(b.open)-S.y(b.close))),fill:color}}));
  }});
  for (const s of strokes){{
    const a=pos.get(s.t1),b=pos.get(s.t2);
    if(a===undefined||b===undefined) continue;
    svg.append(node("line",{{x1:S.x(a),y1:S.y(s.p1),x2:S.x(b),y2:S.y(s.p2),stroke:"#203b5d","stroke-width":2.2,"class":"stroke"}}));
  }}
  const tap=strokes.at(-1),i=pos.get(tap.t2);
  if (i!==undefined) svg.append(node("circle",{{cx:S.x(i),cy:S.y(tap.p2),r:5.5,fill:"#bd3b2a",stroke:"white","stroke-width":1.5}}));
  label(svg,"5M · 收盘 "+bars.at(-1).close+" · "+bars[0].time.slice(5,16)+" 至 "+bars.at(-1).time.slice(5,16));
}}
document.querySelectorAll('.l0-chart').forEach(s=>l0(s,D[Number(s.dataset.item)]));document.querySelectorAll('.inner-chart').forEach(s=>inner(s,D[Number(s.dataset.item)]));
document.getElementById('stock-select').addEventListener('change',e=>{{if(!e.target.value)return;const d=document.getElementById(e.target.value);d.open=true;d.scrollIntoView({{behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'}})}});
}})();
</script></body></html>"""


def _write_atomic(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def render_current(*, payload: dict, run_dir: Path, trade_date: str) -> tuple[str, Path]:
    """Render one validated current snapshot to Telegram text and an offline HTML booklet."""
    items, counts = _normalize(payload, trade_date)
    selection_id = _selection_id(items, trade_date)
    body = _body(items, counts, trade_date, selection_id)
    page = _html(items, counts, trade_date, selection_id)
    destination = Path(run_dir)
    destination.mkdir(parents=True, exist_ok=True)
    body_path = destination / "body.txt"
    chart_path = destination / "daily_buy_charts.html"
    _write_atomic(body_path, body)
    _write_atomic(chart_path, page)
    return body, chart_path


__all__ = ["ALLOWED_BSP_CODES", "render_current"]
