"""Render one offline, current-snapshot stock watch list."""
from __future__ import annotations

import html
import os
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

from .current_priority import TIER_NAMES as _FIRST_BUY_TIERS, watch_tier as selected_watch_tier


_FORMAL_CODES = frozenset({"1B", "2B", "3B", "2B+3B", "1S", "2S", "3S", "2S+3S"})
_SECOND_CODES = frozenset({"2B", "2S"})
_SECOND_STAGES = frozenset({
    "WAIT_DEPARTURE", "DEPARTURE", "SUBLEVEL_CANDIDATE", "FIRST_RETURN",
    "CONFIRMED", "INVALIDATED", "COMPLETED",
})
_SECOND_EXIT_STAGES = frozenset({"INVALIDATED", "COMPLETED"})
_NEAR_REASONS = frozenset({
    "OUTER_DIVERGENCE_WAIT", "INTERNAL_STROKES_WAIT", "INTERNAL_DIVERGENCE_WAIT",
    "ENDPOINT_TRIGGER_WAIT", "FIRST_ANCHOR_REJECTED", "STRUCTURE_WAIT",
})
_REASON_NAMES = {
    "TRIGGERED": "正式确认",
    "OUTER_DIVERGENCE_WAIT": "等待 L0 走势背驰",
    "INTERNAL_STROKES_WAIT": "等待内部笔完整",
    "INTERNAL_DIVERGENCE_WAIT": "等待内部笔背驰",
    "ENDPOINT_TRIGGER_WAIT": "等待端点分型",
    "FIRST_ANCHOR_REJECTED": "一类点证据待完整",
    "STRUCTURE_WAIT": "结构尚待完成",
    "STRUCTURE_INVALIDATED": "结构已失效",
    "DOUBLE_BOTTOM_TOP_WATCH": "双底或双顶观察",
    "CONSOLIDATION_WATCH": "盘整背驰观察",
    "NO_CURRENT_SETUP": "暂无当前形态",
    "WAIT_CENTER_RANGE": "等待中枢范围",
    "CENTER_RANGE_TOUCH": "中枢上下沿重合",
    "L0_TAIL_NOT_READY": "前段尚未确认",
    "L0_DIRECTION_UNAVAILABLE": "方向尚未确定",
    "CURRENT_WALK_SCOPE_WAIT": "等待走势范围对齐",
    "CURRENT_WALK_MEMBERS_WAIT": "等待走势成员确认",
    "CURRENT_SUBLEVEL_CANDIDATE": "下级转折候选",
    "INTERNAL_STROKES_UNAVAILABLE": "内部笔来源不完整",
    "SELL_NOT_SCANNED": "未核验持仓，不查卖点",
    "SELL_SCAN_SKIPPED_UNHELD": "未持仓，不查卖点",
    "SELL_HOLDING_RECHECK_FAILED": "持仓复核未通过",
    "FAILED": "失败",
    "EARLIER_BAR": "时点过早",
    "HOLDING_CHANGED": "持仓变化",
}


def _text(value: Any, limit: int = 260) -> str:
    raw = "" if value is None else str(value)
    clean = "".join(ch for ch in raw if ch in "\n\t" or ord(ch) >= 32).strip()
    if len(clean) > limit:
        clean = clean[: limit - 1] + "…"
    return clean


def _esc(value: Any, limit: int = 260) -> str:
    return html.escape(_text(value, limit), quote=True)


def _verified_sell(row: Mapping[str, Any]) -> bool:
    signal = row.get("recommendation")
    return bool(
        isinstance(signal, Mapping) and signal.get("side") == "sell"
        and row.get("sell_enabled") is True and signal.get("holding_exit_only") is True
    )


def _second_tracks(row: Mapping[str, Any], status: str) -> list[dict[str, Any]]:
    if status in {"FAILED", "EARLIER_BAR", "HOLDING_CHANGED"}:
        return []
    raw_tracks = row.get("second_tracks")
    if not isinstance(raw_tracks, list):
        return []
    tracks = []
    seen = set()
    for raw in raw_tracks:
        if not isinstance(raw, Mapping):
            continue
        code = _text(raw.get("code"), 8)
        stage = _text(raw.get("stage"), 24)
        if (code not in _SECOND_CODES or stage not in _SECOND_STAGES or code in seen
                or (code == "2S" and row.get("sell_enabled") is not True)):
            continue
        seen.add(code)
        price = raw.get("first_price")
        if isinstance(price, bool) or not isinstance(price, (int, float)):
            price = None
        active = raw.get("active") is True and stage not in _SECOND_EXIT_STAGES
        tracks.append({
            "code": code,
            "stage": stage,
            "stage_cn": _text(raw.get("stage_cn"), 80) or stage,
            "detail_cn": _text(raw.get("detail_cn"), 320) or "等待下一根闭合 5 分钟 K 线复核。",
            "next_cn": _text(raw.get("next_cn"), 320) or "继续按当前严格条件跟踪。",
            "active": active,
            "first_time": _text(raw.get("first_time"), 64),
            "first_price": price,
        })
    return tracks


def _sublevel_candidate(row: Mapping[str, Any]) -> dict[str, Any] | None:
    raw = row.get("current_sublevel_candidate")
    if not isinstance(raw, Mapping) or raw.get("formal_bsp") is not False or raw.get("revocable") is not True:
        return None
    code = _text(raw.get("bsp_code"), 8)
    if code not in _FORMAL_CODES or (code.endswith("S") and row.get("sell_enabled") is not True):
        return None
    price = raw.get("price")
    invalidation = raw.get("invalidation_price")
    if (isinstance(price, bool) or not isinstance(price, (int, float))
            or isinstance(invalidation, bool) or not isinstance(invalidation, (int, float))):
        return None
    return {
        "code": code, "price": price, "invalidation_price": invalidation,
        "observed_at": _text(raw.get("observed_at"), 64),
        "fractal_time": _text(raw.get("fractal_time"), 64),
    }


def _normalize(row: Mapping[str, Any], position: int) -> dict[str, Any]:
    status = _text(row.get("status"), 40) or "NO_CURRENT_SIGNAL"
    diagnostic = row.get("diagnostic") if isinstance(row.get("diagnostic"), Mapping) else {}
    signal = row.get("recommendation") if isinstance(row.get("recommendation"), Mapping) else None
    sell_visible = _verified_sell(row)
    candidate = _text(diagnostic.get("candidate_code"), 24)
    hidden_sell = candidate.endswith("S") and not (row.get("sell_enabled") is True or sell_visible)
    if hidden_sell:
        diagnostic = {}
        candidate = ""

    formal = bool(
        status == "TRIGGERED" and not hidden_sell and signal and signal.get("bsp_code") in _FORMAL_CODES
        and signal.get("target_level") == "L0"
        and ((signal.get("side") == "buy" and signal["bsp_code"].endswith("B"))
             or (sell_visible and signal["bsp_code"].endswith("S")))
    )
    if status == "FAILED":
        reason = "FAILED"
        error = _text(row.get("error"), 180)
        reason_cn = {
            "latest_closed_5M_mismatch": "最新行情未对齐本次收盘时点。",
            "insufficient_closed_5M_bars": "有效的 5 分钟 K 线不足 800 根。",
            "offline_cache_miss": "本地没有本次需要的行情缓存。",
        }.get(error.partition(":")[0], f"本轮分析失败。{_text(row.get('error_type'), 60)} {error}".strip())
        next_cn = "检查本轮数据或程序错误后，再重新分析当前收盘截面。"
        checks: Sequence[Any] = ()
        evidence = {}
    elif status == "EARLIER_BAR":
        reason, reason_cn = "EARLIER_BAR", "该结果早于最终收盘时点，已经撤下。"
        next_cn, checks, evidence = "等待同一最终收盘时点重新核验。", (), {}
    elif status == "HOLDING_CHANGED":
        reason, reason_cn = "HOLDING_CHANGED", "持仓状态发生变化，原卖点已经撤下。"
        next_cn, checks, evidence = "更新并重新核验持仓后，再检查当前卖点。", (), {}
    elif hidden_sell:
        reason, reason_cn = "SELL_NOT_SCANNED", "没有已验证可卖持仓，本轮不检查卖点。"
        next_cn, checks, evidence = "如需卖点分析，提供仍在有效期内的真实持仓账本。", (), {}
    else:
        reason = _text(diagnostic.get("reason_code"), 80) or status
        reason_cn = _text(diagnostic.get("reason_cn"), 260) or "当前截面尚无进一步说明。"
        next_cn = _text(diagnostic.get("next_cn"), 260) or "等待下一根闭合 5 分钟 K 线。"
        checks = diagnostic.get("checks") if isinstance(diagnostic.get("checks"), list) else ()
        evidence = diagnostic.get("evidence") if isinstance(diagnostic.get("evidence"), Mapping) else {}
    if formal:
        reason = "TRIGGERED"
        candidate = _text(signal.get("bsp_code"), 24)

    second_tracks = _second_tracks(row, status)
    active_second = [item["code"] for item in second_tracks if item["active"]]
    current_candidate = _sublevel_candidate(row)

    raw_watch = row.get("first_buy_watch")
    watch_tier = selected_watch_tier(row)
    watch_reason = ""
    watch_next = ""
    watch_evidence: Mapping[str, Any] = {}
    if watch_tier is not None:
        watch_reason = _text(raw_watch.get("reason_cn"), 320) or "当前纳入一买观察。"
        watch_next = _text(raw_watch.get("next_cn"), 320) or "等待下一根闭合 5 分钟 K 线复核。"
        if isinstance(raw_watch.get("evidence"), Mapping):
            watch_evidence = raw_watch["evidence"]

    priority = 60
    if formal:
        priority = 0
    elif current_candidate:
        priority = 1
    elif active_second:
        priority = 1
    elif watch_tier is not None:
        priority = 10 + watch_tier
    elif reason == "ENDPOINT_TRIGGER_WAIT":
        priority = 10
    elif reason == "INTERNAL_DIVERGENCE_WAIT":
        priority = 11 if evidence.get("area_shrink") else 12
    elif reason in _NEAR_REASONS:
        priority = 20
    elif reason in {"CONSOLIDATION_WATCH", "DOUBLE_BOTTOM_TOP_WATCH"}:
        priority = 30
    elif reason in {"FAILED", "EARLIER_BAR", "HOLDING_CHANGED"}:
        priority = 90
    return {
        "position": position, "symbol": _text(row.get("symbol"), 32), "name": _text(row.get("name"), 80),
        "status": status, "formal": formal, "candidate": candidate, "reason": reason,
        "reason_cn": reason_cn, "next_cn": next_cn, "checks": checks, "evidence": evidence,
        "priority": priority, "watch_tier": watch_tier, "watch_reason": watch_reason,
        "watch_next": watch_next, "watch_evidence": watch_evidence,
        "second_tracks": second_tracks, "active_second": active_second,
        "current_candidate": current_candidate,
    }


def _check_html(raw: Any) -> str:
    if not isinstance(raw, Mapping):
        return ""
    state = _text(raw.get("state"), 12).upper()
    if state not in {"PASS", "WAIT", "FAIL"}:
        state = "WAIT"
    mark = {"PASS": "✓ 通过", "WAIT": "… 尚待确认", "FAIL": "× 未通过"}[state]
    return (
        f'<li class="check {state.lower()}"><b>{mark} {_esc(raw.get("label_cn"), 60)}</b>'
        f'<span>{_esc(raw.get("detail_cn"), 220)}</span></li>'
    )


def _evidence_html(evidence: Mapping[str, Any], *, watch: bool = False) -> str:
    labels = {
        "area_shrink": "面积缩小", "divergence_confirmed": "可比段力度减弱",
        "price_extended": "价格创新极值", "strict_macd_divergence": "严格背驰",
        "tail_endpoint": "末段端点", "matched_fractal_price": "分型价格",
        "macd_rolling": "MACD 拐头", "stroke_count": "内部笔数",
        "outer_ref_area": "外层参照面积", "outer_curr_area": "外层当前面积",
        "outer_area_shrink": "外层面积缩小", "invalidation_price": "失效价",
        "outer_strict_macd_divergence": "走势严格背驰",
        "reference_extreme": "参照极值", "current_extreme": "当前极值",
        "dif_divergence": "DIF 减弱", "dea_divergence": "DEA 减弱",
        "dd": "后中枢成员低点", "tail_low": "末段低点", "prior_low": "前低",
        "rebound_high": "反弹高点", "center_floor": "中枢下沿",
        "reference_area": "参照走势面积" if watch else "参照面积",
        "current_area": "当前走势面积" if watch else "当前面积",
        "pen_reference_area": "参照笔面积", "pen_current_area": "当前笔面积",
    }
    pairs = []
    for key, label in labels.items():
        value = evidence.get(key)
        if isinstance(value, (str, int, float)):
            display = ("是" if value else "否") if isinstance(value, bool) else value
            pairs.append(f'<span><b>{label}</b> {_esc(display, 80)}</span>')
    return '<div class="evidence">' + "".join(pairs) + "</div>" if pairs else ""


def _second_track_html(track: Mapping[str, Any]) -> str:
    active = track["active"]
    state = "当前已确认" if track["stage"] == "CONFIRMED" else ("正在跟踪" if active else "已退出")
    first = ""
    if track.get("first_price") is not None:
        first = f'<span><b>一类点 {_esc(track["first_price"], 40)}</b>'
        if track.get("first_time"):
            first += f'　{_esc(track["first_time"], 64)}'
        first += "</span>"
    return (
        f'<div class="second-track {"active" if active else "closed"}">'
        f'<div><b>{_esc(track["code"], 8)} · {_esc(track["stage_cn"], 80)}</b>'
        f'<span>{state}</span>{first}</div>'
        f'<p>{_esc(track["detail_cn"], 340)}</p>'
        f'<p class="next"><b>{"当下还差" if active and track["stage"] != "CONFIRMED" else "下一步"}</b> {_esc(track["next_cn"], 340)}</p></div>'
    )


def _sublevel_candidate_html(candidate: Mapping[str, Any] | None) -> str:
    if not candidate:
        return ""
    return (
        '<div class="second-track active"><div>'
        f'<b>{_esc(candidate["code"], 8)} · 下级转折候选</b><span>当下提示，可撤销</span></div>'
        f'<p>笔级近似　端点 {_esc(candidate["price"], 40)}　分型 {_esc(candidate["fractal_time"], 64)}</p>'
        f'<p class="next"><b>失效价</b> {_esc(candidate["invalidation_price"], 40)}　'
        '父级 L0 尚未落段，每根闭合 K 线继续复核。</p></div>'
    )


def _card(row: Mapping[str, Any]) -> str:
    formal = bool(row["formal"])
    watch_tier = row.get("watch_tier")
    label = "正式确认" if formal else {
        "STRUCTURE_INVALIDATED": "已失效", "FAILED": "数据未通过", "EARLIER_BAR": "已撤下",
        "HOLDING_CHANGED": "已撤下", "SELL_SCAN_SKIPPED_UNHELD": "跳过卖点",
        "NO_CURRENT_SETUP": "暂无形态",
    }.get(row["reason"], "观察中，未确认")
    candidate = _text(row["candidate"], 24)
    if candidate.startswith("PZBC_") or row["reason"] == "DOUBLE_BOTTOM_TOP_WATCH":
        candidate += " · 仅观察"
    elif row["reason"] == "STRUCTURE_INVALIDATED":
        candidate += " · 已失效"
    elif candidate and not formal:
        candidate += " · 未确认"
    checks = "".join(_check_html(item) for item in row["checks"])
    watch = ""
    if watch_tier in _FIRST_BUY_TIERS:
        watch = (
            f'<div class="first-buy-watch tier-{watch_tier}">'
            f'<div><b>{_FIRST_BUY_TIERS[watch_tier]} · 一买观察</b>'
            f'<span>三档只观察，不代表正式买点</span></div>'
            f'<p>{_esc(row["watch_reason"], 340)}</p>'
            f'<p class="next"><b>本档下一步</b> {_esc(row["watch_next"], 340)}</p>'
            f'{_evidence_html(row["watch_evidence"], watch=True)}</div>'
        )
        label = f"{_FIRST_BUY_TIERS[watch_tier]} · 仅观察"
    second = "".join(_second_track_html(item) for item in row["second_tracks"])
    second += _sublevel_candidate_html(row["current_candidate"])
    if row["active_second"] and not formal:
        label = "二类持续跟踪 · 未确认"
    search = f'{row["symbol"]} {row["name"]}'.lower()
    return (
        f'<article class="stock-card {"confirmed" if formal else "watching"}" '
        f'data-search="{_esc(search, 130)}" data-reason="{_esc(row["reason"], 80)}" '
        f'data-watch-tier="{watch_tier or ""}" data-second-track="{_esc(",".join(row["active_second"]), 20)}">'
        f'<header><div><strong>{_esc(row["symbol"], 32)} {_esc(row["name"], 80)}</strong>'
        f'<small>{_esc(candidate, 50)}</small></div><span class="state">{label}</span></header>'
        f'<p class="reason">{_esc(row["reason_cn"], 280)}</p>'
        f'{second}'
        f'{watch}'
        f'{("<ul>" + checks + "</ul>") if checks else ""}'
        f'<p class="next"><b>下一步</b> {_esc(row["next_cn"], 280)}</p>'
        f'{_evidence_html(row["evidence"])}</article>'
    )


def _document(payload: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> str:
    counts = Counter(str(row["reason"]) for row in rows)
    tier_counts = Counter(row["watch_tier"] for row in rows if row.get("watch_tier") in _FIRST_BUY_TIERS)
    second_counts = Counter(code for row in rows for code in row["active_second"])
    summary = "".join(
        f'<span><b>{_esc(_REASON_NAMES.get(code, code), 60)}</b> {count}</span>'
        for code, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )
    options = "".join(
        f'<option value="{_esc(code, 80)}">{_esc(_REASON_NAMES.get(code, code), 60)} {count}</option>'
        for code, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )
    tier_total = sum(tier_counts.values())
    tier_summary = "".join(
        f'<span><b>{label}</b> {tier_counts[tier]}</span>'
        for tier, label in _FIRST_BUY_TIERS.items()
    )
    tier_options = (
        f'<option value="tiers">只看一买三档 {tier_total}</option>'
        + "".join(
            f'<option value="{tier}">{label} {tier_counts[tier]}</option>'
            for tier, label in _FIRST_BUY_TIERS.items()
        )
    )
    second_summary = (
        f'<span><b>二买跟踪</b> {second_counts["2B"]}</span>'
        f'<span><b>持仓二卖跟踪</b> {second_counts["2S"]}</span>'
    )
    second_options = (
        f'<option value="2B">二买跟踪 {second_counts["2B"]}</option>'
        f'<option value="2S">持仓二卖跟踪 {second_counts["2S"]}</option>'
    )
    cards = "".join(_card(row) for row in rows)
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股当下买卖点观察清单</title><style>
:root{{--ink:#17354b;--muted:#607586;--line:#d8e2e8;--ok:#08705e;--wait:#9a5a19;--bad:#a74335}}
*{{box-sizing:border-box}}body{{margin:0;background:#f3f6f8;color:var(--ink);font:16px/1.55 "Times New Roman",KaiTi,STKaiti,serif}}
main{{max-width:1120px;margin:auto;padding:22px}}h1{{margin:0;font-size:26px}}.subtitle{{color:var(--muted);margin:4px 0 14px}}
.summary{{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}}.summary span{{padding:5px 9px;background:white;border:1px solid var(--line);border-radius:7px}}
.tools{{position:sticky;top:0;z-index:2;display:grid;grid-template-columns:1fr 190px 190px 190px;gap:8px;padding:10px 0;background:#f3f6f8}}
input,select,button{{font:inherit;border:1px solid #bdcbd4;border-radius:7px;padding:8px 10px;background:white;color:var(--ink)}}
.stock-card{{background:white;border:1px solid var(--line);border-left:5px solid #b9803d;border-radius:10px;padding:13px 15px;margin:9px 0}}
.stock-card.confirmed{{border-left-color:var(--ok)}}.stock-card header{{display:flex;justify-content:space-between;gap:8px;align-items:start}}
.stock-card header div{{display:flex;gap:9px;align-items:baseline;flex-wrap:wrap}}.stock-card small{{color:var(--muted)}}
.state{{white-space:nowrap;padding:3px 8px;border-radius:14px;background:#fff0d9;color:#854a08}}.confirmed .state{{background:#e2f3ee;color:#075e50}}
.reason,.next{{margin:8px 0}}ul{{list-style:none;margin:6px 0;padding:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}}
.check{{padding:6px 8px;border-radius:6px;background:#f5f7f8}}.check b{{margin-right:5px}}.check span{{color:var(--muted)}}
.check.pass b{{color:var(--ok)}}.check.wait b{{color:var(--wait)}}.check.fail b{{color:var(--bad)}}
.evidence{{display:flex;gap:6px;flex-wrap:wrap;color:var(--muted);font-size:14px}}.evidence span{{background:#f4f7f8;padding:2px 6px;border-radius:4px}}
.first-buy-watch{{margin:9px 0;padding:9px 11px;border-radius:8px;background:#eef7f4;border:1px solid #c7e3da}}
.first-buy-watch>div{{display:flex;gap:10px;align-items:center;flex-wrap:wrap}}.first-buy-watch>div b{{color:var(--ok)}}
.first-buy-watch>div span{{font-size:14px;color:#8b4d0d}}.first-buy-watch p{{margin:6px 0}}
.second-track{{margin:9px 0;padding:9px 11px;border-radius:8px;background:#eef4fa;border:1px solid #c8dae9}}
.second-track>div{{display:flex;gap:10px;align-items:center;flex-wrap:wrap}}.second-track>div b{{color:#215b83}}
.second-track>div span{{font-size:14px;color:var(--muted)}}.second-track.active>div span:first-of-type{{color:var(--ok)}}
.second-track.closed{{background:#f4f5f6;border-color:#d9dfe3}}.second-track p{{margin:6px 0}}
.pager{{display:flex;justify-content:center;align-items:center;gap:10px;margin:15px}}#empty{{text-align:center;padding:35px;color:var(--muted)}}
@media(max-width:640px){{main{{padding:12px}}.tools{{grid-template-columns:1fr}}ul{{grid-template-columns:1fr}}.stock-card header{{display:block}}.state{{display:inline-block;margin-top:5px}}}}
</style></head><body><main>
<h1>A股 5分钟当下 L0 观察清单</h1><p class="subtitle">收盘时点 {_esc(payload.get("expected_bar_time"), 40)}　生成时间 {_esc(payload.get("generated_at"), 40)}　每页 50 只</p>
<div class="summary">{second_summary}{tier_summary}{summary}</div>
<div class="tools"><input id="search" type="search" placeholder="搜索股票代码或名称" autocomplete="off"><select id="secondTrack"><option value="">全部二类状态</option>{second_options}</select><select id="watchTier"><option value="">全部股票</option>{tier_options}</select><select id="reason"><option value="">全部原因</option>{options}</select></div>
<section id="cards">{cards}</section><p id="empty" hidden>没有符合筛选条件的股票。</p>
<div class="pager"><button id="prev" type="button">上一页</button><span id="page"></span><button id="next" type="button">下一页</button></div>
</main><script>
(()=>{{const all=[...document.querySelectorAll('.stock-card')],size=50;let page=1;
const q=document.getElementById('search'),reason=document.getElementById('reason'),watchTier=document.getElementById('watchTier'),secondTrack=document.getElementById('secondTrack'),label=document.getElementById('page');
function filtered(){{const term=q.value.trim().toLowerCase(),group=reason.value,tier=watchTier.value,second=secondTrack.value;return all.filter(x=>(!term||x.dataset.search.includes(term))&&(!group||x.dataset.reason===group)&&(!tier||(tier==='tiers'?Boolean(x.dataset.watchTier):x.dataset.watchTier===tier))&&(!second||x.dataset.secondTrack.split(',').includes(second)))}}
function filterRows(reset=false){{if(reset)page=1;const rows=filtered(),pages=Math.max(1,Math.ceil(rows.length/size));page=Math.min(page,pages);all.forEach(x=>x.hidden=true);rows.slice((page-1)*size,page*size).forEach(x=>x.hidden=false);label.textContent=`第 ${{page}} / ${{pages}} 页，共 ${{rows.length}} 只`;document.getElementById('empty').hidden=rows.length>0;document.getElementById('prev').disabled=page<=1;document.getElementById('next').disabled=page>=pages}}
q.addEventListener('input',()=>filterRows(true));reason.addEventListener('change',()=>filterRows(true));watchTier.addEventListener('change',()=>filterRows(true));secondTrack.addEventListener('change',()=>filterRows(true));document.getElementById('prev').onclick=()=>{{page--;filterRows()}};document.getElementById('next').onclick=()=>{{page++;filterRows()}};filterRows();
}})();</script></body></html>'''


def write_current_watch(payload: Mapping[str, Any], output_dir: str | Path) -> Path:
    """Write a self-contained watch list from one already evaluated payload."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
        raise ValueError("payload results must be a list")
    normalized = [_normalize(row, index) for index, row in enumerate(payload["results"])
                  if isinstance(row, Mapping)]
    normalized.sort(key=lambda row: (row["priority"], row["position"]))
    target_dir = Path(output_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "watch.html"
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(_document(payload, normalized), encoding="utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _second_document(payload: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> str:
    cards = "".join(
        f'<article class="stock-card watching"><header><strong>{_esc(row["symbol"], 32)} '
        f'{_esc(row["name"], 80)}</strong></header>'
        + "".join(_second_track_html(item) for item in row["second_tracks"])
        + _sublevel_candidate_html(row["current_candidate"])
        + "</article>"
        for row in rows if row["second_tracks"] or row["current_candidate"]
    )
    unavailable = payload.get("unavailable_count", 0)
    if type(unavailable) is not int or unavailable < 0:
        unavailable = 0
    empty = "" if cards else '<p id="empty">当前没有二、三类买卖点跟踪或下级候选。</p>'
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股二类买卖点持续跟踪</title><style>
:root{{--ink:#17354b;--muted:#607586;--line:#d8e2e8;--ok:#08705e}}
*{{box-sizing:border-box}}body{{margin:0;background:#f3f6f8;color:var(--ink);font:16px/1.55 "Times New Roman",KaiTi,STKaiti,serif}}
main{{max-width:980px;margin:auto;padding:22px}}h1{{margin:0;font-size:26px}}.subtitle{{color:var(--muted);margin:5px 0 14px}}
.notice{{padding:9px 11px;background:#fff3df;border-radius:8px;color:#8b4d0d}}.stock-card{{background:white;border:1px solid var(--line);border-radius:10px;padding:13px 15px;margin:9px 0}}
.second-track{{margin:9px 0;padding:9px 11px;border-radius:8px;background:#eef4fa;border:1px solid #c8dae9}}
.second-track>div{{display:flex;gap:10px;align-items:center;flex-wrap:wrap}}.second-track>div b{{color:#215b83}}.second-track>div span{{font-size:14px;color:var(--muted)}}
.second-track.active>div span:first-of-type{{color:var(--ok)}}.second-track.closed{{background:#f4f5f6;border-color:#d9dfe3}}.second-track p{{margin:6px 0}}.next{{color:var(--muted)}}
#empty{{text-align:center;padding:35px;color:var(--muted)}}@media(max-width:640px){{main{{padding:12px}}}}
</style></head><body><main><h1>二类买卖点持续跟踪</h1>
<p class="subtitle">本轮时点 {_esc(payload.get("expected_bar_time"), 40)}　生成时间 {_esc(payload.get("generated_at"), 40)}　数据暂缺 {unavailable}</p>
<p class="notice">下级候选是逐 K 线当下提示，可撤销，不写入一类点账本，不作为正式信号。</p>
{cards}{empty}</main></body></html>'''


def write_second_watch(payload: Mapping[str, Any], output_dir: str | Path) -> Path:
    """Write the intraday second-point tracker without reading state or sending messages."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
        raise ValueError("payload results must be a list")
    normalized = [_normalize(row, index) for index, row in enumerate(payload["results"])
                  if isinstance(row, Mapping)]
    normalized = [row for row in normalized if row["second_tracks"] or row["current_candidate"]]
    normalized.sort(key=lambda row: (0 if row["active_second"] else 1, row["position"]))
    target_dir = Path(output_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "second_watch.html"
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(_second_document(payload, normalized), encoding="utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


__all__ = ["write_current_watch", "write_second_watch"]
