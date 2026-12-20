from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Export official L0-L3 centers and render them on the L0-L4 BSP review page."""

import argparse
import hashlib
import html
import json
from pathlib import Path
from typing import Any, Mapping, Sequence


LEVELS = ("L0", "L1", "L2", "L3", "L4")
CENTER_LEVELS = ("L0", "L1", "L2", "L3")
CENTER_STATE_LABELS = {
    "LEFT_INSIDE_PARENT": "父段内已离开",
    "PARENT_BOUNDARY_NO_LEAVE": "父段边界（无同父段离开）",
    "LIVE_TAIL_OPEN": "实时尾部（可重绘）",
}


def _rows(value: Any, key: str = "segments") -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        value = value.get(key) or []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in value if isinstance(row, Mapping)]


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
    except (TypeError, ValueError):
        return []


def _as_int(value: Any, default: int = -1) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _segment_payload(row: Mapping[str, Any]) -> dict[str, Any] | None:
    roots = _roots(row)
    if not roots:
        return None
    return {
        "idx": row.get("idx"),
        "name": row.get("name") or "",
        "direction": row.get("direction") or row.get("dir") or "",
        "p1": row.get("p1"),
        "p2": row.get("p2"),
        "low": row.get("low"),
        "high": row.get("high"),
        "t1": row.get("t1") or "",
        "t2": row.get("t2") or "",
        "root_start": min(roots),
        "root_end": max(roots),
    }


def build_center_layers_payload(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Export official L0-L3 centers with segment and root-L0 provenance."""
    raw_levels = bundle.get("levels") or {}
    raw_centers = bundle.get("centers_by_level") or {}
    exported_levels: dict[str, dict[str, Any]] = {}
    for level in CENTER_LEVELS:
        source_segments = _rows(raw_levels.get(level))
        segment_by_idx = {
            int(row["idx"]): row
            for row in source_segments
            if row.get("idx") is not None
        }
        centers: list[dict[str, Any]] = []
        for raw_center in _rows(raw_centers.get(level), "centers"):
            segment_indices = [int(value) for value in (raw_center.get("segment_indices") or [])]
            missing = [idx for idx in segment_indices if idx not in segment_by_idx]
            if missing:
                raise ValueError(f"{level} center {raw_center.get('center_id')} references missing segments {missing}")
            member_segments = [segment_by_idx[idx] for idx in segment_indices]
            roots = sorted({root for row in member_segments for root in _roots(row)})
            if not roots:
                raise ValueError(f"{level} center {raw_center.get('center_id')} has no root-L0 provenance")
            center = dict(raw_center)
            lifecycle_state = str(raw_center.get("lifecycle_state") or "")
            if lifecycle_state not in CENTER_STATE_LABELS:
                lifecycle_state = (
                    "LEFT_INSIDE_PARENT"
                    if raw_center.get("leave_seg_idx") is not None
                    else "PARENT_BOUNDARY_NO_LEAVE"
                )
            center.update(
                {
                    "center_key": f"{level}:C{raw_center.get('center_id')}",
                    "level": level,
                    "start_time": str(member_segments[0].get("t1") or ""),
                    "end_time": str(member_segments[-1].get("t2") or ""),
                    "root_start": roots[0],
                    "root_end": roots[-1],
                    "source_root_l0_segment_indices": roots,
                    "source_segment_names": [str(row.get("name") or row.get("idx") or "") for row in member_segments],
                    "lifecycle_state": lifecycle_state,
                    "lifecycle_label": CENTER_STATE_LABELS[lifecycle_state],
                    "is_sure": bool(
                        raw_center.get(
                            "is_sure",
                            all(bool(row.get("is_sure", True)) for row in member_segments),
                        )
                    ),
                }
            )
            centers.append(center)
        centers.sort(key=lambda row: (int(row["root_start"]), int(row["root_end"]), str(row["center_key"])))
        exported_levels[level] = {
            "level": level,
            "source_segment_level": level,
            "source_segment_count": len(source_segments),
            "center_count": len(centers),
            "state_counts": {
                state: sum(center["lifecycle_state"] == state for center in centers)
                for state in CENTER_STATE_LABELS
            },
            "centers": centers,
        }

    manifest = dict(bundle.get("manifest") or {})
    payload: dict[str, Any] = {
        "schema_version": "chan_l0_l3_centers_v1",
        "generated_at": str(bundle.get("generated_at") or ""),
        "symbol": str(bundle.get("symbol") or ""),
        "base_level": str(bundle.get("base_level") or ""),
        "source": {
            "schema_version": str(bundle.get("schema_version") or ""),
            "manifest_revision": str(manifest.get("revision") or ""),
            "algorithm_revision": str(manifest.get("algorithm_revision") or ""),
            "level_revisions": {
                level: str(dict(manifest.get("level_revisions") or {}).get(level) or "")
                for level in CENTER_LEVELS
            },
            "center_level_revisions": {
                level: str(dict(manifest.get("center_level_revisions") or {}).get(level) or "")
                for level in CENTER_LEVELS
            },
        },
        "total_center_count": sum(layer["center_count"] for layer in exported_levels.values()),
        "state_counts": {
            state: sum(
                layer["state_counts"][state] for layer in exported_levels.values()
            )
            for state in CENTER_STATE_LABELS
        },
        "levels": exported_levels,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["data_revision"] = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def _event_payload(
    event: Mapping[str, Any],
    *,
    l0_by_idx: Mapping[int, Mapping[str, Any]],
    l1_by_idx: Mapping[int, Mapping[str, Any]],
    l0_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    critical = dict(event.get("critical_leg") or {})
    roots = [int(root) for root in (critical.get("root_l0_segment_indices") or [])]
    if not roots:
        return None
    locator = dict(event.get("locator_confirmation") or {})
    critical_l1 = dict(l1_by_idx.get(_as_int(critical.get("segment_idx"))) or {})
    confirmed = str(locator.get("status") or "") == "CONFIRMED"
    previous_l0 = dict(l0_by_idx.get(_as_int(locator.get("previous_leg_segment_idx"))) or {})
    terminal_l0 = dict(l0_by_idx.get(_as_int(locator.get("terminal_leg_segment_idx"))) or {})
    side = str(event.get("side") or "")
    event_price = float(event.get("event_price") or 0.0)
    critical_l0 = [row for row in l0_rows if int(row.get("root_start") or -1) in set(roots)]
    if side == "buy":
        anchor_leg = min(critical_l0, key=lambda row: abs(float(row.get("low") or row.get("p2") or 0.0) - event_price), default={})
    else:
        anchor_leg = min(critical_l0, key=lambda row: abs(float(row.get("high") or row.get("p2") or 0.0) - event_price), default={})
    confirmation_price = terminal_l0.get("p2") if terminal_l0 else event_price
    confirmation_time = terminal_l0.get("t2") if terminal_l0 else locator.get("confirmed_at") or ""
    return {
        "event_id": event.get("event_id") or "",
        "event_revision": event.get("event_revision") or "",
        "bsp_code": event.get("bsp_code") or "",
        "bsp_type": event.get("bsp_type"),
        "family": event.get("bsp_family") or "",
        "side": side,
        "target_level": event.get("target_level") or "",
        "event_time": event.get("event_time") or "",
        "structure_time": critical_l1.get("t2") or event.get("event_time") or "",
        "event_price": event_price,
        "state": event.get("analysis_state") or event.get("state") or "",
        "root_start": min(roots),
        "root_end": max(roots),
        "anchor_root": _as_int(anchor_leg.get("root_start"), max(roots)),
        "marker_root": _as_int(
            terminal_l0.get("root_end"),
            _as_int(locator.get("evidence_complete_at_root_l0_idx"), max(roots)),
        ),
        "confirmation_price": confirmation_price,
        "confirmation_time": confirmation_time,
        "confirmed": confirmed,
        "confirmed_at": locator.get("confirmed_at") or "",
        "confirmation_scope": locator.get("confirmation_scope") or "",
        "external_reversal_required": locator.get("external_reversal_required"),
        "previous_l0_segment_idx": locator.get("previous_leg_segment_idx"),
        "terminal_l0_segment_idx": locator.get("terminal_leg_segment_idx"),
        "previous_l0": previous_l0,
        "terminal_l0": terminal_l0,
        "locator_reason": locator.get("reason") or "",
        "is_current_snapshot_tail": locator.get("is_current_snapshot_tail") is True,
        "center": dict(event.get("center") or {}),
        "evidence": dict(event.get("evidence") or {}),
        "revisions": dict(event.get("revisions") or {}),
    }


def build_review_html(bundle: Mapping[str, Any], bsp: Mapping[str, Any]) -> str:
    raw_levels = bundle.get("levels") or {}
    levels: dict[str, list[dict[str, Any]]] = {}
    all_roots: list[int] = []
    for level in LEVELS:
        compact = [item for row in _rows(raw_levels.get(level)) if (item := _segment_payload(row))]
        levels[level] = compact
        for row in compact:
            all_roots.extend((int(row["root_start"]), int(row["root_end"])))
    if not all_roots:
        raise ValueError("official bundle has no root-L0 provenance")

    l0_by_idx = {int(row["idx"]): row for row in levels["L0"] if row.get("idx") is not None}
    l1_by_idx = {int(row["idx"]): row for row in levels["L1"] if row.get("idx") is not None}
    events = [
        item
        for raw in _rows(bsp, "events")
        if (
            item := _event_payload(
                raw,
                l0_by_idx=l0_by_idx,
                l1_by_idx=l1_by_idx,
                l0_rows=levels["L0"],
            )
        )
    ]
    merged_by_event = {
        str(source["event_id"]): item
        for item in _rows(bsp, "trade_opportunities")
        if item.get("merged_bsp_code")
        for source in item.get("source_events") or []
    }
    confirmed = []
    seen_opportunities: set[str] = set()
    for event in events:
        trade = merged_by_event.get(str(event["event_id"]))
        if trade:
            event["opportunity_id"] = trade["opportunity_id"]
            event["merged_bsp_code"] = trade["merged_bsp_code"]
        if not event["confirmed"]:
            continue
        if trade and trade["opportunity_id"] in seen_opportunities:
            continue
        confirmed.append({
            **event, "bsp_code": event.get("merged_bsp_code") or event["bsp_code"],
            "source_event_ids": [source["event_id"] for source in trade["source_events"]] if trade else [event["event_id"]],
        })
        if trade:
            seen_opportunities.add(trade["opportunity_id"])
    center_layers = build_center_layers_payload(bundle)
    centers_by_level = {
        level: list(center_layers["levels"][level]["centers"])
        for level in CENTER_LEVELS
    }
    root_min, root_max = min(all_roots), max(all_roots)
    level_counts = {level: len(levels[level]) for level in LEVELS}
    payload = {
        "symbol": str(bsp.get("symbol") or "XAUUSD"),
        "base_level": str(bsp.get("base_level") or "1M"),
        "root_min": root_min,
        "root_max": root_max,
        "root_count": root_max - root_min + 1,
        "levels": levels,
        "centers_by_level": centers_by_level,
        "center_counts": {
            level: int(center_layers["levels"][level]["center_count"])
            for level in CENTER_LEVELS
        },
        "state_counts": dict(center_layers["state_counts"]),
        "center_data_revision": center_layers["data_revision"],
        "events": events,
        "confirmed_events": confirmed,
        "event_count": int(bsp.get("event_count") or len(events)),
        "triggered_count": int(bsp.get("triggered_count") or 0),
        "actionable_triggered_count": int(bsp.get("actionable_triggered_count") or 0),
        "as_of_root_l0_idx": bsp.get("as_of_root_l0_idx"),
        "latest_market_time": bsp.get("latest_market_time") or "",
        "snapshot_revision": bsp.get("snapshot_revision") or "",
        "manifest_revision": bsp.get("manifest_revision") or "",
        "generation_revision": bsp.get("generation_revision") or "",
        "rules_revision": next(
            (
                str(dict(event.get("revisions") or {}).get("bsp_rules_revision") or "")
                for event in _rows(bsp, "events")
                if dict(event.get("revisions") or {}).get("bsp_rules_revision")
            ),
            "",
        ),
    }
    embedded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    confirmed_rows = "".join(
        "<tr>"
        f"<td><b class='{'buy' if event['side'] == 'buy' else 'sell'}'>{html.escape(str(event['bsp_code']))}</b></td>"
        f"<td>{html.escape(str(event['structure_time']))}</td>"
        f"<td>{float(event['event_price']):.2f} → {float(event['confirmation_price']):.2f}</td>"
        f"<td>{event['root_start']}-{event['root_end']}</td>"
        f"<td>L0 {event['previous_l0_segment_idx']} → {event['terminal_l0_segment_idx']}</td>"
        f"<td>{html.escape(str(event['confirmed_at']))}</td>"
        "</tr>"
        for event in confirmed
    ) or "<tr><td colspan='6'>没有历史区间套确认点</td></tr>"

    focus_buttons = "".join(
        f"<button class='focus-signal' data-root='{event['marker_root']}'>"
        f"信号{i + 1} · {html.escape(str(event['bsp_code']))} · root {event['marker_root']}</button>"
        for i, event in enumerate(events)
    )
    review_rows = "".join(
        "<tr class='review-row' "
        f"data-event-id='{html.escape(str(event['event_id']), quote=True)}' "
        f"data-machine-code='{html.escape(str(event['bsp_code']), quote=True)}' "
        f"data-root='{event['marker_root']}'>"
        f"<td><button class='focus-review' type='button'>定位</button><br><span class='mono'>{i + 1}</span></td>"
        f"<td><b class='{'buy' if event['side'] == 'buy' else 'sell'}'>{html.escape(str(event['bsp_code']))}</b>"
        f"<br><span class='mono'>{html.escape(str(event['state']))}</span></td>"
        f"<td>{html.escape(str(event['structure_time']))}<br>{float(event['event_price']):.2f}</td>"
        f"<td>{'已确认' if event['confirmed'] else '仅结构候选'}<br><span class='mono'>{html.escape(str(event['locator_reason']))}</span></td>"
        "<td><select class='structure-verdict'><option value=''>待审核</option>"
        "<option value='match'>结构符合</option><option value='wrong_type'>位置对但类型错</option>"
        "<option value='false_positive'>机器误报</option><option value='uncertain'>暂不确定</option></select></td>"
        "<td><select class='manual-code'><option value=''>请选择</option>"
        "<option>1B</option><option>2B</option><option>3B</option><option>1S</option><option>2S</option><option>3S</option>"
        "<option value='NOT_BSP'>不是买卖点</option></select></td>"
        f"<td><span class='mini-label'>结构时间</span><input class='manual-structure-time' value='{html.escape(str(event['structure_time']), quote=True)}'>"
        f"<span class='mini-label'>结构价</span><input class='manual-structure-price' type='number' step='any' value='{float(event['event_price'])}'></td>"
        "<td><select class='confirmation-verdict'><option value=''>待审核</option>"
        "<option value='match'>确认状态/位置符合</option><option value='wrong_location'>确认位置错</option>"
        "<option value='should_confirm'>机器漏确认</option><option value='should_not_confirm'>机器不应确认</option>"
        "<option value='not_applicable'>不审核确认层</option><option value='uncertain'>暂不确定</option></select>"
        f"<span class='mini-label'>确认时间</span><input class='manual-confirmation-time' value='{html.escape(str(event['confirmation_time']) if event['confirmed'] else '', quote=True)}'>"
        f"<span class='mini-label'>确认root</span><input class='manual-confirmation-root' type='number' step='1' value='{event['marker_root'] if event['confirmed'] else ''}'>"
        f"<span class='mini-label'>确认价</span><input class='manual-confirmation-price' type='number' step='any' value='{event['confirmation_price'] if event['confirmed'] else ''}'></td>"
        "<td><textarea class='manual-note' rows='2' placeholder='分歧原因/人工规则依据'></textarea></td></tr>"
        for i, event in enumerate(events)
    ) or "<tr><td colspan='9'>没有可审核的机器BSP事件</td></tr>"
    level_cards = "".join(
        f"<div class='metric'><span>{level}</span><b>{count}</b></div>"
        for level, count in level_counts.items()
    )
    center_cards = "".join(
        f"<div class='metric'><span>{level}中枢</span><b>{len(centers_by_level[level])}</b></div>"
        for level in CENTER_LEVELS
    )
    center_rows = "".join(
        "<tr>"
        f"<td><b>{level}C{center.get('center_id')}</b></td>"
        f"<td>{center.get('parent_level')} · {center.get('parent_segment_name')}（#{center.get('parent_segment_idx')}）</td>"
        f"<td>{html.escape(str(center.get('lifecycle_label') or ''))}</td>"
        f"<td>{center.get('start_time')} → {center.get('end_time')}</td>"
        f"<td>{center.get('start_seg_idx')}-{center.get('end_seg_idx')}（核心 {center.get('core_start_seg_idx')}-{center.get('core_end_seg_idx')}）</td>"
        f"<td>{center.get('zd')} / {center.get('zg')}</td>"
        f"<td>{center.get('dd')} / {center.get('gg')}</td>"
        f"<td>{center.get('root_start')}-{center.get('root_end')}</td>"
        f"<td>{center.get('segment_count')}（延伸 {len(center.get('extension_segment_indices') or [])}）</td>"
        "</tr>"
        for level in CENTER_LEVELS
        for center in centers_by_level[level]
    ) or "<tr><td colspan='9'>L0-L3均无已形成中枢</td></tr>"

    template = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><link rel="icon" href="data:,">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__SYMBOL__ L0-L3严格中枢与L1 BSP人工审核</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#20374e;--text:#e8f0f8;--muted:#8da4b9;--buy:#39d98a;--sell:#ff6476;--gold:#ffd166;--blue:#5bb8ff;--purple:#b790ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 "Microsoft YaHei","Segoe UI",sans-serif}.wrap{max-width:1680px;margin:auto;padding:22px}h1{margin:0;font-size:27px}h2{margin:0 0 10px;font-size:18px}.sub{color:var(--muted);margin:4px 0 14px}.banner{padding:12px 15px;border:1px solid #765c20;background:#2c2614;border-radius:10px;color:#ffe39a}.banner b{color:#fff}.metrics{display:grid;grid-template-columns:repeat(8,minmax(90px,1fr));gap:8px;margin:12px 0}.metric,.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px}.metric{padding:10px 12px}.metric span{color:var(--muted);font-size:12px;display:block}.metric b{font-size:20px}.panel{padding:14px;margin:12px 0}.toolbar{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:9px}.toolbar button,.toggle{border:1px solid #294963;background:#102338;color:#dceafa;padding:7px 10px;border-radius:8px;cursor:pointer}.toolbar button.active{border-color:var(--buy);color:#76edb5}.toggle input{vertical-align:-2px}.focuses{display:flex;gap:7px;flex-wrap:wrap;margin-top:9px}.focus-signal{border-color:#6d5b29!important;color:#ffe096!important}#chart{display:block;width:100%;height:auto;background:#071521;border-radius:8px}.legend{display:flex;gap:15px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin-top:8px}.swatch{display:inline-block;width:17px;height:4px;margin-right:5px;vertical-align:3px}.buy{color:var(--buy)}.sell{color:var(--sell)}table{width:100%;border-collapse:collapse}th,td{padding:8px;border-bottom:1px solid #20374e;text-align:left}th{color:var(--muted);font-weight:500}.notes{display:grid;grid-template-columns:1fr 1fr;gap:12px}.note{background:#091724;border-left:3px solid var(--blue);padding:9px 11px;margin:7px 0}.warn{border-left-color:var(--gold)}code{color:#82d3ff}.mono{font:12px/1.5 Consolas,monospace;color:#9bb0c3;word-break:break-all}@media(max-width:1050px){.metrics{grid-template-columns:repeat(4,1fr)}.notes{grid-template-columns:1fr}}@media(max-width:650px){.wrap{padding:10px}.metrics{grid-template-columns:repeat(2,1fr)}}
.review-table{min-width:1650px}.table-scroll{overflow:auto}.review-table th,.review-table td{vertical-align:top}.review-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0}.review-actions button,.focus-review,.remove-missed{border:1px solid #37617f;background:#102d44;color:#e8f0f8;padding:7px 11px;border-radius:7px;cursor:pointer}.review-actions label{display:flex;gap:7px;align-items:center}select,input,textarea{width:100%;min-width:110px;border:1px solid #294963;background:#091724;color:#e8f0f8;padding:6px;border-radius:6px}.mini-label{display:block;color:var(--muted);font-size:11px;margin-top:5px}.progress-ok{color:var(--buy)}.progress-warn{color:var(--gold)}
</style></head><body><main class="wrap">
<h1>__SYMBOL__ L0-L3严格中枢与L1 BSP人工审核</h1>
<div class="sub">真实__SYMBOL__ __BASE_LEVEL__数据 · official L0共__ROOT_COUNT__根 · L0-L4叠加在同一坐标系 · 规则版本 <code>__RULES_REVISION__</code></div>
<div class="banner"><b>口径：</b>图中__CONFIRMED_COUNT__处大标签是最终快照中的“L1 BSP + L1关键段内部L0背驰”历史确认位置；当前可执行 <code>TRIGGERED = __TRIGGERED__</code>。空心圆是L1 BSP结构极值，三角形才是末端L0确认位置。历史确认不等于已经由逐prefix回放证明的实时成交信号。</div>
<section class="metrics">__LEVEL_CARDS____CENTER_CARDS__<div class="metric"><span>L1结构BSP</span><b>__EVENT_COUNT__</b></div><div class="metric"><span>历史内部确认</span><b>__CONFIRMED_COUNT__</b></div><div class="metric"><span>当前TRIGGERED</span><b class="sell">__TRIGGERED__</b></div></section>
<section class="panel"><div class="toolbar">
<button data-window="1000" class="active">全部</button><button data-window="500">最近500</button><button data-window="250">最近250</button><button id="pan-left">向左</button><button id="pan-right">向右</button><button id="reset">复位</button>
<label class="toggle"><input type="checkbox" data-level="L0" checked> L0</label><label class="toggle"><input type="checkbox" data-level="L1" checked> L1</label><label class="toggle"><input type="checkbox" data-level="L2" checked> L2</label><label class="toggle"><input type="checkbox" data-level="L3" checked> L3</label><label class="toggle"><input type="checkbox" data-level="L4" checked> L4</label><label class="toggle"><input type="checkbox" data-center-level="L0" checked> L0中枢</label><label class="toggle"><input type="checkbox" data-center-level="L1" checked> L1中枢</label><label class="toggle"><input type="checkbox" data-center-level="L2" checked> L2中枢</label><label class="toggle"><input type="checkbox" data-center-level="L3" checked> L3中枢</label><label class="toggle"><input id="show-candidates" type="checkbox" checked> 全部结构BSP</label><label class="toggle"><input id="show-labels" type="checkbox" checked> 文字信号标注</label>
</div><svg id="chart" viewBox="0 0 1580 820" role="img" aria-label="L0到L4同图及BSP信号位置"></svg>
<div class="legend"><span><i class="swatch" style="background:#748ba1"></i>L0</span><span><i class="swatch" style="background:#5bb8ff"></i>L1</span><span><i class="swatch" style="background:#ffd166"></i>L2</span><span><i class="swatch" style="background:#b790ff"></i>L3</span><span><i class="swatch" style="background:#48d597"></i>L4</span><span style="color:#9aaec0">▧ L0中枢</span><span style="color:#5bb8ff">▧ L1中枢</span><span style="color:#ffad4d">▧ L2中枢</span><span style="color:#b790ff">▧ L3中枢（实框ZD/ZG，虚框DD/GG）</span><span>LEFT＝父段内已离开</span><span>PARENT END＝父段边界无离开</span><span style="color:#ff6476">LIVE＝实时尾部可重绘</span><span>○ L1 BSP结构极值</span><span>▲/▼ 末端L0确认位置</span></div>
<div class="focuses">__FOCUS_BUTTONS__</div></section>
<section class="panel"><h2>L0-L3 中枢明细</h2><div class="note">彩色实框是中枢核心区间 <code>ZD-ZG</code>；同色虚框是参与中枢线段的完整波动区间 <code>DD-GG</code>。正式中枢只在唯一已确认最终父段内从零重扫，不允许跨父段借用 leave；没有最终父段时正式中枢为空。当前 official 尾部若存在唯一 <code>boundary_pending</code> 父单元，允许用同一扫描器在同一 <code>centers_by_level</code> 中暴露 <code>LIVE_TAIL_OPEN</code> 观察中枢；它固定不可用于正式买卖点，后续快照允许移动或消失。</div><div class="table-scroll"><table><thead><tr><th>中枢</th><th>唯一所属父段</th><th>生命周期</th><th>时间</th><th>构成线段</th><th>ZD / ZG</th><th>DD / GG</th><th>root范围</th><th>线段数</th></tr></thead><tbody>__CENTER_ROWS__</tbody></table></div></section>
<section class="notes"><div class="panel"><h2>图上文字信号的含义</h2><div class="note">粗体第一行：历史确认位置及BSP类型，例如 <b>历史确认位置 3B</b>。</div><div class="note">空心圆定位L1 BSP结构极值；三角形定位末端L0完成内部背驰的端点。二者价格可能不同，禁止拼成一个坐标。</div><div class="note">淡色竖带：产生BSP的L1关键线段对应的根L0范围；虚线/实线分别高亮L0前同向腿与末背驰腿。</div><div class="note warn">当前没有TRIGGERED。图上__CONFIRMED_COUNT__个历史确认点用于人工审核结构与定位，不应直接解释成实盘成交。</div></div>
<div class="panel"><h2>数据与规则检查</h2><div class="note">root范围：<code>__ROOT_RANGE__</code>；as-of：<code>__AS_OF__</code>；最新行情时间：<code>__LATEST_TIME__</code>。</div><div class="note">确认条件：末端L0与前一同向L0走势发生严格MACD力度背驰，且证据根完全位于关键L1线段内部。</div><div class="note">禁止条件：不等待、不引用关键L1线段之后的新L0反向段。</div><div class="note mono">confirmation_scope = critical_l1_internal_l0_divergence</div></div></section>
<section class="panel"><h2>历史内部确认位置</h2><table><thead><tr><th>BSP</th><th>L1 BSP时间</th><th>BSP结构价 → L0确认价</th><th>L1根范围</th><th>L0同向比较腿</th><th>内部确认时间</th></tr></thead><tbody>__CONFIRMED_ROWS__</tbody></table></section>
<section class="panel" id="manual-review"><h2>机器结果与人工划分逐点对照</h2>
<div class="note warn">必须分两层审核：先判“L1买卖点结构是否成立”，再判“内部L0确认状态/位置是否正确”。仅结构候选不等于误报。机器没标但你认为存在的点，要补录为人工漏报，否则无法计算召回率。</div>
<div class="review-actions"><label>审核人 <input id="reviewer" placeholder="可选"></label><button id="save-draft" type="button">保存本机草稿</button><button id="export-review" type="button">导出审核JSON</button><button id="import-review" type="button">导入审核JSON</button><input id="import-file" type="file" accept="application/json" hidden><button id="add-missed" type="button">新增人工漏报点</button><b id="review-progress" class="progress-warn">0 / __EVENT_COUNT__ 已审核</b></div>
<div class="table-scroll"><table class="review-table"><thead><tr><th>#</th><th>机器类型/状态</th><th>机器结构时间/价</th><th>机器确认</th><th>人工结构结论</th><th>人工类型</th><th>人工结构位置</th><th>人工确认结论/位置</th><th>备注</th></tr></thead><tbody id="review-body">__REVIEW_ROWS__</tbody></table></div>
<h2 style="margin-top:18px">人工认为存在、机器未标出的买卖点</h2><div class="table-scroll"><table><thead><tr><th>人工类型</th><th>时间</th><th>价格（可选）</th><th>规则依据/备注</th><th></th></tr></thead><tbody id="missed-body"></tbody></table></div>
</section>
</main><script id="payload" type="application/json">__PAYLOAD__</script>
<script>
const data=JSON.parse(document.getElementById('payload').textContent),svg=document.getElementById('chart'),NS='http://www.w3.org/2000/svg';
const colors={L0:'#748ba1',L1:'#5bb8ff',L2:'#ffd166',L3:'#b790ff',L4:'#48d597'},widths={L0:1,L1:2.4,L2:3.4,L3:5,L4:7},opacity={L0:.28,L1:.92,L2:.72,L3:.6,L4:.48};
const visible={L0:true,L1:true,L2:true,L3:true,L4:true},centerVisible={L0:true,L1:true,L2:true,L3:true},centerColors={L0:'#9aaec0',L1:'#5bb8ff',L2:'#ffad4d',L3:'#b790ff'};let windowCount=1000,windowEnd=data.root_max,showCandidates=true,showLabels=true;
function el(tag,attrs={},text=''){const n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(text)n.textContent=text;return n}
function title(node,text){const t=el('title',{},text);node.append(t);return node}
function clamp(v,a,b){return Math.max(a,Math.min(b,v))}
function viewCount(){return Math.min(windowCount,data.root_max-data.root_min+1)}
function render(){svg.replaceChildren();const W=1580,H=820,L=78,R=30,T=28,B=58,count=viewCount(),xmax=clamp(windowEnd,data.root_min+count-1,data.root_max),xmin=Math.max(data.root_min,xmax-count+1);windowEnd=xmax;
 const rows=[];for(const lv of ['L4','L3','L2','L0','L1'])if(visible[lv])for(const s of data.levels[lv])if(s.root_end>=xmin&&s.root_start<=xmax)rows.push([lv,s]);
 const prices=[];for(const [,s] of rows){for(const v of [s.p1,s.p2,s.low,s.high])if(Number.isFinite(Number(v)))prices.push(Number(v))}for(const lv of ['L0','L1','L2','L3'])if(centerVisible[lv])for(const c of data.centers_by_level[lv])if(c.root_end>=xmin&&c.root_start<=xmax)for(const v of [c.dd,c.zd,c.zg,c.gg])if(Number.isFinite(Number(v)))prices.push(Number(v));for(const e of data.events)if(e.marker_root>=xmin&&e.marker_root<=xmax)for(const v of [e.event_price,e.confirmation_price])if(Number.isFinite(Number(v)))prices.push(Number(v));
 if(!prices.length)return;let ymin=Math.min(...prices),ymax=Math.max(...prices),pad=(ymax-ymin)*.08||1;ymin-=pad;ymax+=pad;const x=r=>L+(r-xmin)/(Math.max(1,xmax-xmin+1))*(W-L-R),y=p=>T+(ymax-p)/(ymax-ymin)*(H-T-B);
 svg.append(el('rect',{x:0,y:0,width:W,height:H,fill:'#071521'}));for(let i=0;i<=6;i++){const p=ymin+(ymax-ymin)*i/6,yy=y(p);svg.append(el('line',{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#173047','stroke-width':1}));svg.append(el('text',{x:8,y:yy+4,fill:'#8098ad','font-size':11},p.toFixed(1)))}
 for(let i=0;i<=10;i++){const root=Math.round(xmin+(xmax-xmin)*i/10),xx=x(root);svg.append(el('line',{x1:xx,y1:T,x2:xx,y2:H-B,stroke:'#102b40','stroke-width':1}));svg.append(el('text',{x:xx-18,y:H-28,fill:'#8098ad','font-size':11},String(root)))}
 for(const lv of ['L0','L1','L2','L3'])if(centerVisible[lv])for(const c of data.centers_by_level[lv].filter(c=>c.root_end>=xmin&&c.root_start<=xmax)){const color=centerColors[lv],isLive=c.lifecycle_state==='LIVE_TAIL_OPEN',x1=x(Math.max(xmin,c.root_start)),x2=x(Math.min(xmax,c.root_end)+1),parent=`${c.parent_level} ${c.parent_segment_name} (#${c.parent_segment_idx})`,common={'class':`center-box center-${lv.toLowerCase()}`,'data-center-level':lv,'data-center-id':String(c.center_id),'data-center-state':c.lifecycle_state,x:x1,width:Math.max(2,x2-x1)};if(Number.isFinite(Number(c.dd))&&Number.isFinite(Number(c.gg))){const outer=el('rect',{...common,y:y(Number(c.gg)),height:Math.max(2,y(Number(c.dd))-y(Number(c.gg))),fill:color,'fill-opacity':.018,stroke:isLive?'#ff6476':color,'stroke-opacity':isLive?.9:.25,'stroke-width':isLive?2:1,'stroke-dasharray':isLive?'8 4':'3 5'});title(outer,`${lv}中枢#${c.center_id} 完整区间 | ${c.lifecycle_label} | 唯一父段 ${parent} | DD ${c.dd} / GG ${c.gg} | root ${c.root_start}-${c.root_end}`);svg.append(outer)}const core=el('rect',{...common,y:y(Number(c.zg)),height:Math.max(2,y(Number(c.zd))-y(Number(c.zg))),fill:isLive?'#ff6476':color,'fill-opacity':isLive?.1:{L0:.05,L1:.09,L2:.12,L3:.15}[lv],stroke:isLive?'#ff6476':color,'stroke-opacity':.82,'stroke-width':isLive?2.6:{L0:1,L1:1.5,L2:2,L3:2.4}[lv],'stroke-dasharray':isLive?'8 4':(lv==='L0'?'2 2':(lv==='L1'?'6 3':''))});title(core,`${lv}中枢#${c.center_id} | ${c.lifecycle_label} | 唯一父段 ${parent} | ZD ${c.zd} / ZG ${c.zg} | DD ${c.dd} / GG ${c.gg} | ${lv}#${c.start_seg_idx}-${c.end_seg_idx} | root ${c.root_start}-${c.root_end}`);svg.append(core)}
 for(const [lv,s] of rows){const line=el('line',{x1:x(s.root_start),y1:y(Number(s.p1)),x2:x(s.root_end+1),y2:y(Number(s.p2)),stroke:colors[lv],'stroke-width':widths[lv],opacity:opacity[lv],'stroke-linecap':'round'});title(line,`${lv} ${s.name||s.idx} | ${s.t1} → ${s.t2} | root ${s.root_start}-${s.root_end}`);svg.append(line)}
 if(showCandidates)for(const e of data.events.filter(e=>!e.confirmed&&e.marker_root>=xmin&&e.marker_root<=xmax)){const buy=e.side==='buy',c=el('circle',{cx:x(e.marker_root+.5),cy:y(Number(e.event_price)),r:4,fill:buy?'#39d98a':'#ff6476',stroke:'#07111d','stroke-width':1.5,opacity:.86});title(c,`${e.bsp_code} 结构候选 | ${e.structure_time} | ${e.event_price} | ${e.locator_reason}`);svg.append(c)}
 const visibleSignals=data.confirmed_events.filter(e=>e.marker_root>=xmin&&e.marker_root<=xmax);for(let i=0;i<visibleSignals.length;i++){const e=visibleSignals[i],buy=e.side==='buy',cx=x(e.marker_root+1),cy=y(Number(e.confirmation_price)),ax=x(e.anchor_root+.5),ay=y(Number(e.event_price)),bandX=x(e.root_start),bandW=Math.max(3,x(e.root_end+1)-bandX);svg.append(el('rect',{x:bandX,y:T,width:bandW,height:H-T-B,fill:buy?'#39d98a':'#ff6476',opacity:.08,stroke:buy?'#39d98a':'#ff6476','stroke-width':1,'stroke-dasharray':'5 5'}));for(const [kind,leg] of [['previous',e.previous_l0],['terminal',e.terminal_l0]])if(leg&&Number.isFinite(Number(leg.p1))){const hi=el('line',{x1:x(leg.root_start),y1:y(Number(leg.p1)),x2:x(leg.root_end+1),y2:y(Number(leg.p2)),stroke:kind==='terminal'?(buy?'#5bf0aa':'#ff8794'):'#ffffff','stroke-width':kind==='terminal'?5:4,opacity:.96,'stroke-dasharray':kind==='previous'?'7 5':'','stroke-linecap':'round'});title(hi,`${kind==='terminal'?'末同向背驰腿':'前同向比较腿'} L0#${leg.idx} | ${leg.t1} → ${leg.t2} | ${leg.p1} → ${leg.p2}`);svg.append(hi)}svg.append(el('line',{x1:ax,y1:ay,x2:cx,y2:cy,stroke:buy?'#39d98a':'#ff6476','stroke-width':1.2,'stroke-dasharray':'4 4',opacity:.85}));const anchor=el('circle',{cx:ax,cy:ay,r:6,fill:'#071521',stroke:buy?'#39d98a':'#ff6476','stroke-width':2});title(anchor,`L1 BSP结构极值 ${e.bsp_code} | ${e.event_price} | root ${e.anchor_root}`);svg.append(anchor);const marker=el('path',{d:buy?`M ${cx} ${cy-9} L ${cx+9} ${cy+7} L ${cx-9} ${cy+7} Z`:`M ${cx} ${cy+9} L ${cx+9} ${cy-7} L ${cx-9} ${cy-7} Z`,fill:buy?'#39d98a':'#ff6476',stroke:'#ffffff','stroke-width':1.5});title(marker,`历史内部确认 ${e.bsp_code} | ${e.confirmation_time} | L0确认价 ${e.confirmation_price} | L1 BSP价 ${e.event_price}`);svg.append(marker);
  if(showLabels){const bw=310,bh=78,preferRight=cx<W*.76;let bx=preferRight?cx+18:cx-bw-18,by=buy?cy-bh-20:cy+20;bx=clamp(bx,L+2,W-R-bw-2);by=clamp(by,T+2,H-B-bh-2);const edgeX=preferRight?bx:bx+bw,edgeY=by+bh/2;svg.append(el('line',{x1:cx,y1:cy,x2:edgeX,y2:edgeY,stroke:buy?'#39d98a':'#ff6476','stroke-width':1.5}));svg.append(el('rect',{x:bx,y:by,width:bw,height:bh,rx:8,fill:'#0b1c2a',stroke:buy?'#39d98a':'#ff6476','stroke-width':1.7,opacity:.97}));svg.append(el('text',{x:bx+10,y:by+18,fill:buy?'#5be8a3':'#ff8492','font-size':14,'font-weight':700},`历史确认位置 ${e.bsp_code}（非TRIGGERED）`));svg.append(el('text',{x:bx+10,y:by+38,fill:'#e7f0f8','font-size':12},`L1 BSP价 ${Number(e.event_price).toFixed(2)} → L0确认价 ${Number(e.confirmation_price).toFixed(2)}`));svg.append(el('text',{x:bx+10,y:by+57,fill:'#c4d3df','font-size':11},`L0#${e.previous_l0_segment_idx} → L0#${e.terminal_l0_segment_idx} 内部走势背驰`));svg.append(el('text',{x:bx+10,y:by+72,fill:'#93a9bc','font-size':10},`${e.confirmation_time} | root ${e.marker_root}`))}}
 svg.append(el('text',{x:L,y:18,fill:'#91a8bc','font-size':12},`显示 root ${xmin}-${xmax} | ${Object.entries(data.center_counts).map(([lv,n])=>`${lv}中枢 ${n}`).join(' / ')} | 历史确认 ${visibleSignals.length} | 当前TRIGGERED ${data.triggered_count}`));
}
function focusRoot(root){windowCount=160;windowEnd=clamp(Number(root)+80,data.root_min+159,data.root_max);document.querySelectorAll('[data-window]').forEach(x=>x.classList.remove('active'));render();document.getElementById('chart').scrollIntoView({behavior:'smooth',block:'center'})}
function addMissedRow(value={}){const tr=document.createElement('tr');tr.className='missed-row';tr.innerHTML=`<td><select class="missed-code"><option value="">请选择</option><option>1B</option><option>2B</option><option>3B</option><option>1S</option><option>2S</option><option>3S</option></select></td><td><input class="missed-time" placeholder="YYYY-MM-DD HH:mm:ss"></td><td><input class="missed-price" type="number" step="any"></td><td><textarea class="missed-note" rows="2"></textarea></td><td><button type="button" class="remove-missed">删除</button></td>`;tr.querySelector('.missed-code').value=value.manual_bsp_code||'';tr.querySelector('.missed-time').value=value.manual_event_time||'';tr.querySelector('.missed-price').value=value.manual_event_price??'';tr.querySelector('.missed-note').value=value.note||'';tr.querySelector('.remove-missed').onclick=()=>{tr.remove();persistDraft()};tr.querySelectorAll('input,select,textarea').forEach(x=>x.addEventListener('change',persistDraft));document.getElementById('missed-body').append(tr)}
const BSP_CODES=new Set(['1B','2B','3B','1S','2S','3S']),STRUCTURE_DECISIONS=new Set(['match','wrong_type','false_positive']),CONFIRMATION_DECISIONS=new Set(['match','wrong_location','should_confirm','should_not_confirm','not_applicable']);
function numberOrNull(input){if(input.value.trim()==='')return null;const value=Number(input.value);return Number.isFinite(value)?value:null}
function validationErrors(events,missed){const errors=[];for(const e of events){if(!STRUCTURE_DECISIONS.has(e.structure_verdict))errors.push(`${e.event_id}:structure_not_decided`);else if(e.structure_verdict==='match'&&e.manual_bsp_code!==e.machine_bsp_code)errors.push(`${e.event_id}:match_code_mismatch`);else if(e.structure_verdict==='wrong_type'&&(!BSP_CODES.has(e.manual_bsp_code)||e.manual_bsp_code===e.machine_bsp_code))errors.push(`${e.event_id}:wrong_type_code_invalid`);else if(e.structure_verdict==='false_positive'&&e.manual_bsp_code!=='NOT_BSP')errors.push(`${e.event_id}:false_positive_code_invalid`);if((e.structure_verdict==='match'||e.structure_verdict==='wrong_type')&&(!e.manual_structure_time||e.manual_structure_price===null))errors.push(`${e.event_id}:manual_structure_location_missing`);if(!CONFIRMATION_DECISIONS.has(e.confirmation_verdict))errors.push(`${e.event_id}:confirmation_not_decided`);const locationComplete=Boolean(e.manual_confirmation_time)&&e.manual_confirmation_root!==null&&e.manual_confirmation_price!==null,locationEqualsMachine=e.manual_confirmation_time===e.machine_confirmation_time&&e.manual_confirmation_root===e.machine_confirmation_root&&e.manual_confirmation_price===e.machine_confirmation_price;if((e.confirmation_verdict==='wrong_location'||e.confirmation_verdict==='should_confirm')&&!locationComplete)errors.push(`${e.event_id}:manual_confirmation_location_missing`);if(e.machine_confirmed&&e.confirmation_verdict==='should_confirm')errors.push(`${e.event_id}:confirmed_cannot_should_confirm`);if(!e.machine_confirmed&&(e.confirmation_verdict==='wrong_location'||e.confirmation_verdict==='should_not_confirm'))errors.push(`${e.event_id}:pending_confirmation_verdict_invalid`);if(e.confirmation_verdict==='match'&&e.machine_confirmed&&!locationEqualsMachine)errors.push(`${e.event_id}:confirmation_match_location_mismatch`);if(e.confirmation_verdict==='wrong_location'&&e.machine_confirmed&&locationComplete&&locationEqualsMachine)errors.push(`${e.event_id}:wrong_location_equals_machine`);if(e.confirmation_verdict==='match'&&!e.machine_confirmed&&(e.manual_confirmation_time||e.manual_confirmation_root!==null||e.manual_confirmation_price!==null))errors.push(`${e.event_id}:pending_match_has_confirmation_location`)}for(const [i,e] of missed.entries())if(!BSP_CODES.has(e.manual_bsp_code)||!e.manual_event_time)errors.push(`missed_${i}:code_or_time_missing`);return errors}
function collectReview(){const machine_events=[...document.querySelectorAll('.review-row')].map(row=>{const machine=data.events.find(e=>e.event_id===row.dataset.eventId)||{};return {event_id:row.dataset.eventId,event_revision:machine.event_revision||'',machine_bsp_code:row.dataset.machineCode,machine_structure_time:machine.structure_time||'',machine_raw_event_time:machine.event_time||'',machine_event_price:machine.event_price,machine_state:machine.state||'',machine_confirmed:Boolean(machine.confirmed),machine_confirmation_time:machine.confirmed?machine.confirmation_time||'':'',machine_confirmation_root:machine.confirmed?machine.marker_root:null,machine_confirmation_price:machine.confirmed?Number(machine.confirmation_price):null,root_l0_idx:machine.marker_root,structure_verdict:row.querySelector('.structure-verdict').value,manual_bsp_code:row.querySelector('.manual-code').value,manual_structure_time:row.querySelector('.manual-structure-time').value.trim(),manual_structure_price:numberOrNull(row.querySelector('.manual-structure-price')),confirmation_verdict:row.querySelector('.confirmation-verdict').value,manual_confirmation_time:row.querySelector('.manual-confirmation-time').value.trim(),manual_confirmation_root:numberOrNull(row.querySelector('.manual-confirmation-root')),manual_confirmation_price:numberOrNull(row.querySelector('.manual-confirmation-price')),note:row.querySelector('.manual-note').value.trim()}});const allMissed=[...document.querySelectorAll('.missed-row')].map(row=>({manual_bsp_code:row.querySelector('.missed-code').value,manual_event_time:row.querySelector('.missed-time').value.trim(),manual_event_price:numberOrNull(row.querySelector('.missed-price')),note:row.querySelector('.missed-note').value.trim()}));const missed_events=allMissed.filter(x=>x.manual_bsp_code||x.manual_event_time||x.note),errors=validationErrors(machine_events,missed_events),structure_reviewed=machine_events.filter(x=>STRUCTURE_DECISIONS.has(x.structure_verdict)).length,confirmation_reviewed=machine_events.filter(x=>CONFIRMATION_DECISIONS.has(x.confirmation_verdict)).length,complete=machine_events.length>0&&structure_reviewed===machine_events.length&&confirmation_reviewed===machine_events.length&&errors.length===0;const summary={machine_event_count:machine_events.length,structure_reviewed_count:structure_reviewed,confirmation_reviewed_count:confirmation_reviewed,structure_match_count:machine_events.filter(x=>x.structure_verdict==='match').length,wrong_type_count:machine_events.filter(x=>x.structure_verdict==='wrong_type').length,false_positive_count:machine_events.filter(x=>x.structure_verdict==='false_positive').length,manual_missed_count:missed_events.length,validation_error_count:errors.length};return {schema_version:'chan_bsp_manual_review_v1',reviewer:document.getElementById('reviewer').value.trim(),reviewed_at:new Date().toISOString(),source:{symbol:data.symbol,base_level:data.base_level,as_of_root_l0_idx:data.as_of_root_l0_idx,latest_market_time:data.latest_market_time,rules_revision:data.rules_revision,snapshot_revision:data.snapshot_revision,manifest_revision:data.manifest_revision,generation_revision:data.generation_revision},comparison_status:complete?'COMPLETE':'INCOMPLETE',validation_errors:errors,summary,machine_events,missed_events}}
const storageKey=`chan-bsp-review:${data.symbol}:${data.base_level}:${data.as_of_root_l0_idx}:${data.snapshot_revision}:${data.manifest_revision}:${data.generation_revision}:${data.rules_revision}`;
function updateProgress(){const result=collectReview(),node=document.getElementById('review-progress');node.textContent=`结构 ${result.summary.structure_reviewed_count}/${result.summary.machine_event_count}；确认 ${result.summary.confirmation_reviewed_count}/${result.summary.machine_event_count}；人工漏报 ${result.summary.manual_missed_count}；待完成/校验 ${result.summary.validation_error_count}`;node.className=result.comparison_status==='COMPLETE'?'progress-ok':'progress-warn'}
function persistDraft(){localStorage.setItem(storageKey,JSON.stringify(collectReview()));updateProgress()}
function applyReview(saved){if(!saved||saved.schema_version!=='chan_bsp_manual_review_v1')throw new Error('审核JSON schema_version不匹配');const expectedSource={symbol:data.symbol,base_level:data.base_level,as_of_root_l0_idx:data.as_of_root_l0_idx,rules_revision:data.rules_revision,snapshot_revision:data.snapshot_revision,manifest_revision:data.manifest_revision,generation_revision:data.generation_revision};for(const [key,value] of Object.entries(expectedSource))if(saved.source?.[key]!==value)throw new Error(`审核JSON ${key}不匹配，已拒绝导入`);const currentSignatures=data.events.map(x=>`${x.event_id}:${x.event_revision||''}`).sort(),savedSignatures=(saved.machine_events||[]).map(x=>`${x.event_id}:${x.event_revision||''}`).sort();if(JSON.stringify(currentSignatures)!==JSON.stringify(savedSignatures))throw new Error('审核JSON事件ID/revision集合不匹配，已拒绝导入');document.getElementById('reviewer').value=saved.reviewer||'';const byId=new Map(saved.machine_events.map(x=>[x.event_id,x]));document.querySelectorAll('.review-row').forEach(row=>{const x=byId.get(row.dataset.eventId);row.querySelector('.structure-verdict').value=x.structure_verdict||'';row.querySelector('.manual-code').value=x.manual_bsp_code||'';row.querySelector('.manual-structure-time').value=x.manual_structure_time||'';row.querySelector('.manual-structure-price').value=x.manual_structure_price??'';row.querySelector('.confirmation-verdict').value=x.confirmation_verdict||'';row.querySelector('.manual-confirmation-time').value=x.manual_confirmation_time||'';row.querySelector('.manual-confirmation-root').value=x.manual_confirmation_root??'';row.querySelector('.manual-confirmation-price').value=x.manual_confirmation_price??'';row.querySelector('.manual-note').value=x.note||''});document.getElementById('missed-body').replaceChildren();(saved.missed_events||[]).forEach(addMissedRow);updateProgress()}
function restoreDraft(){const raw=localStorage.getItem(storageKey);if(!raw)return;try{applyReview(JSON.parse(raw))}catch(error){console.warn(error)}}
function exportReview(){const result=collectReview(),blob=new Blob([JSON.stringify(result,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${data.symbol}_${data.base_level}_BSP_manual_review_${data.as_of_root_l0_idx}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
document.querySelectorAll('[data-window]').forEach(b=>b.onclick=()=>{windowCount=Number(b.dataset.window);windowEnd=data.root_max;document.querySelectorAll('[data-window]').forEach(x=>x.classList.remove('active'));b.classList.add('active');render()});document.querySelectorAll('[data-level]').forEach(c=>c.onchange=()=>{visible[c.dataset.level]=c.checked;render()});document.querySelectorAll('[data-center-level]').forEach(c=>c.onchange=()=>{centerVisible[c.dataset.centerLevel]=c.checked;render()});document.getElementById('show-candidates').onchange=e=>{showCandidates=e.target.checked;render()};document.getElementById('show-labels').onchange=e=>{showLabels=e.target.checked;render()};document.getElementById('pan-left').onclick=()=>{const count=viewCount();windowEnd=Math.max(data.root_min+count-1,windowEnd-Math.round(count*.6));render()};document.getElementById('pan-right').onclick=()=>{windowEnd=Math.min(data.root_max,windowEnd+Math.round(viewCount()*.6));render()};document.getElementById('reset').onclick=()=>{windowCount=1000;windowEnd=data.root_max;document.querySelectorAll('[data-window]').forEach(x=>x.classList.toggle('active',x.dataset.window==='1000'));render()};document.querySelectorAll('.focus-signal').forEach(b=>b.onclick=()=>focusRoot(b.dataset.root));document.querySelectorAll('.focus-review').forEach(b=>b.onclick=()=>focusRoot(b.closest('.review-row').dataset.root));document.querySelectorAll('.review-row input,.review-row select,.review-row textarea').forEach(x=>x.addEventListener('change',persistDraft));document.querySelectorAll('.structure-verdict').forEach(x=>x.addEventListener('change',()=>{const row=x.closest('.review-row'),code=row.querySelector('.manual-code');if(x.value==='match')code.value=row.dataset.machineCode;if(x.value==='false_positive')code.value='NOT_BSP';persistDraft()}));document.getElementById('reviewer').addEventListener('change',persistDraft);document.getElementById('save-draft').onclick=persistDraft;document.getElementById('export-review').onclick=exportReview;document.getElementById('add-missed').onclick=()=>{addMissedRow();persistDraft()};document.getElementById('import-review').onclick=()=>document.getElementById('import-file').click();document.getElementById('import-file').onchange=async e=>{const file=e.target.files[0];if(!file)return;try{applyReview(JSON.parse(await file.text()));persistDraft()}catch(error){alert(error.message)}};restoreDraft();updateProgress();render();
</script></body></html>'''
    replacements = {
        "__SYMBOL__": html.escape(payload["symbol"]),
        "__BASE_LEVEL__": html.escape(payload["base_level"]),
        "__RULES_REVISION__": html.escape(payload["rules_revision"]),
        "__ROOT_COUNT__": payload["root_count"],
        "__TRIGGERED__": payload["triggered_count"],
        "__LEVEL_CARDS__": level_cards,
        "__CENTER_CARDS__": center_cards,
        "__EVENT_COUNT__": payload["event_count"],
        "__CONFIRMED_COUNT__": len(confirmed),
        "__FOCUS_BUTTONS__": focus_buttons,
        "__ROOT_RANGE__": f"{root_min}-{root_max}",
        "__AS_OF__": payload["as_of_root_l0_idx"],
        "__LATEST_TIME__": html.escape(payload["latest_market_time"]),
        "__CONFIRMED_ROWS__": confirmed_rows,
        "__CENTER_ROWS__": center_rows,
        "__REVIEW_ROWS__": review_rows,
        "__PAYLOAD__": embedded,
    }
    for key, value in replacements.items():
        template = template.replace(key, str(value))
    return template


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--bsp", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--centers-output",
        type=Path,
        help="L0-L3 center JSON path (default: <symbol>_<base_level>_L0_L3_centers.json beside HTML)",
    )
    args = parser.parse_args()
    bundle = json.loads(args.bundle.read_text(encoding="utf-8-sig"))
    bsp = json.loads(args.bsp.read_text(encoding="utf-8-sig"))
    centers = build_center_layers_payload(bundle)
    output = build_review_html(bundle, bsp)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(output, encoding="utf-8")
    centers_output = args.centers_output or args.output.with_name(
        f"{centers['symbol']}_{centers['base_level']}_L0_L3_centers.json"
    )
    centers_output.parent.mkdir(parents=True, exist_ok=True)
    centers_output.write_text(json.dumps(centers, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "ok",
                "html": str(args.output),
                "html_bytes": args.output.stat().st_size,
                "centers_json": str(centers_output),
                "centers_json_bytes": centers_output.stat().st_size,
                "center_counts": {
                    level: centers["levels"][level]["center_count"]
                    for level in CENTER_LEVELS
                },
                "center_data_revision": centers["data_revision"],
            },
            ensure_ascii=False,
        )
    )
    return 0
