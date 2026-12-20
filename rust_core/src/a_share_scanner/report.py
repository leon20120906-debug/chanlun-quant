from __future__ import annotations

import csv
import html
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .buy_chart_report import render_buy_chart_report
from .position_ledger import held_sell_candidate_verified


REPORT_FIELDS = (
    "rank",
    "symbol",
    "name",
    "side",
    "side_label",
    "bsp_code",
    "bsp_label",
    "target_level",
    "candidate_bucket",
    "candidate_bucket_label",
    # Keep the lane in the fixed CSV contract as well as canonical JSON.  The
    # supervisor uses JSON as the authority, while this field makes the flat
    # projection auditable and prevents a lane from disappearing in transit.
    "analysis_lane",
    "analysis_state",
    "readiness_status",
    "trigger_status",
    "event_time",
    "confirmation_time",
    "evidence_confirmation_time",
    "completion_evidence_time",
    "confirmation_time_basis",
    "first_discovered_at",
    "first_observed_market_time",
    "snapshot_evaluated_at",
    "event_price",
    "signal_kind",
    "signal_confirmed",
    "signal_time",
    "signal_price",
    "fractal_confirmation_time",
    "formal_completion",
    "signal_proof_revision",
    "current_price",
    "target_status",
    "target_price",
    "target_space_pct",
    "target_space_direction",
    "target_reference_price",
    "target_reference_time",
    "target_basis",
    "target_basis_code",
    "target_unavailable_reason",
    "target_revision",
    "target_conditional_on_confirmation",
    "entry_gap_pct",
    "event_age_bars",
    "max_event_age_bars",
    "confirmation_age_minutes",
    "confirmation_age_trading_minutes",
    "confirmation_wall_age_minutes",
    "confirmation_lag_bars",
    "formal_bsp",
    "is_prospective",
    "event_id",
    "event_revision",
    "first_observed_trade_date",
    "first_observed_at",
    "observation_mode",
    "historical_claim_revision",
    "historical_rules_fingerprint",
    "official_engine",
    "bsp_rules_revision",
    "invalidation_price",
    "invalidation_rule",
    "state",
    "prediction_stage",
    "missing_confirmation",
    "trigger_conditions",
    "first_seen_at",
    "first_seen_market_time",
    "observed_at",
)


def _atomic_write_text(path: Path, text: str, *, encoding: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding=encoding)
    temp.replace(path)
    return path


def _json(path: Path, value: Any) -> Path:
    return _atomic_write_text(
        path,
        json.dumps(value, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _flat_candidate(item: Mapping[str, Any]) -> dict[str, Any]:
    row = {field: item.get(field, "") for field in REPORT_FIELDS}
    freshness = item.get("freshness") or {}
    for field in ("event_age_bars", "max_event_age_bars", "confirmation_age_minutes",
                  "confirmation_age_trading_minutes", "confirmation_wall_age_minutes", "confirmation_lag_bars"):
        row[field] = freshness.get(field, item.get(field, ""))
    invalidation = item.get("invalidation")
    invalidation_map = (
        dict(invalidation) if isinstance(invalidation, Mapping) else {}
    )
    row["invalidation_price"] = invalidation_map.get("price", "")
    row["invalidation_rule"] = invalidation_map.get("rule", "")
    target = item.get("structural_target")
    target_map = dict(target) if isinstance(target, Mapping) else {}
    row["target_status"] = target_map.get("status", "NOT_COMPUTED")
    row["target_price"] = target_map.get("target_price", "")
    row["target_space_pct"] = target_map.get("target_space_pct", "")
    row["target_space_direction"] = target_map.get("space_direction", "")
    row["target_reference_price"] = target_map.get("reference_price", "")
    row["target_reference_time"] = target_map.get("reference_time", "")
    row["target_basis"] = target_map.get("basis", "未计算")
    row["target_basis_code"] = target_map.get("basis_code", "")
    row["target_unavailable_reason"] = target_map.get(
        "unavailable_reason", "TARGET_NOT_COMPUTED"
    )
    row["target_revision"] = target_map.get("target_revision", "")
    row["target_conditional_on_confirmation"] = target_map.get(
        "conditional_on_confirmation", ""
    )
    row["signal_proof_revision"] = (item.get("signal_evidence") or {}).get("evidence_revision", "")
    for field in ("missing_confirmation", "trigger_conditions"):
        value = item.get(field, item.get("missing_proofs", []) if field == "missing_confirmation" else [])
        row[field] = json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict, tuple)) else value
    return row


_TARGET_REASON_LABELS = {
    "TARGET_NOT_COMPUTED": "目标尚未计算",
    "SOURCE_EVENT_NOT_VERIFIED": "来源事件未通过独立证明核验",
    "BSP_CODE_SIDE_INVALID": "买卖点类型与方向不一致",
    "REFERENCE_PRICE_INVALID": "缺少有效收盘参考价",
    "REFERENCE_TIME_INVALID": "缺少有效行情截止时间",
    "SOURCE_EVENT_TIME_INVALID": "来源事件时间无效",
    "REFERENCE_TIME_BEFORE_SOURCE_EVENT": "行情截止时间早于来源事件时间",
    "SOURCE_MARKET_DATA_TIME_INVALID": "来源行情截止时间无效",
    "REFERENCE_TIME_BEFORE_MARKET_DATA_TIME": "目标参考时间早于来源行情截止时间",
    "SOURCE_FORMAL_MARKET_TIME_INVALID": "正式信号行情确认时间无效",
    "REFERENCE_TIME_BEFORE_FORMAL_CONFIRMATION": "目标参考时间早于正式信号确认时间",
    "STRUCTURE_PROOF_MISSING": "缺少可核验的同级结构证明",
    "FINAL_CENTER_EVIDENCE_MISSING": "缺少末个中枢证据",
    "FINAL_CENTER_EVIDENCE_INVALID": "末个中枢证据格式无效",
    "FINAL_CENTER_TEMPORAL_IDENTITY_INVALID": "末个中枢时序身份无法核验",
    "FINAL_CENTER_LEVELS_INVALID": "末个中枢结构价位无效",
    "FINAL_CENTER_FRONT_DOMAIN_INVALID": "末个中枢不在已确认前端来源域内",
    "FINAL_CENTER_GATE_MISMATCH": "末个中枢与原结构资格门不一致",
    "DEPARTURE_LEG_EVIDENCE_MISSING": "缺少离开段证据",
    "DEPARTURE_LEG_NOT_CONFIRMED": "离开段尚未确认",
    "DEPARTURE_LEG_PRICES_INVALID": "离开段价格证据无效",
    "DEPARTURE_LEG_TIME_INVALID": "离开段时间证据无效",
    "DEPARTURE_LEG_AFTER_REFERENCE_TIME": "离开段晚于当前行情截止时间",
    "DEPARTURE_LEG_DIRECTION_INVALID": "离开段方向与买卖点不一致",
    "DEPARTURE_LEG_PRICE_DIRECTION_INVALID": "离开段价格方向无效",
    "TARGET_SPACE_NONFINITE": "结构目标空间不是有效有限数值",
    "NO_POSITIVE_DIRECTIONAL_SPACE": "当前价已越过可用结构参考，无剩余顺向空间",
}


def _target_reason_label(reason: Any) -> str:
    code = str(reason or "TARGET_NOT_COMPUTED")
    return _TARGET_REASON_LABELS.get(code, f"结构目标不可用（{code}）")


def _target_display_values(item: Mapping[str, Any]) -> tuple[str, str, str]:
    """Return target price, directional space, and basis for report surfaces."""

    row = _flat_candidate(item)
    status = str(row.get("target_status") or "NOT_COMPUTED")
    basis = str(row.get("target_basis") or "未计算")
    target = item.get("structural_target")
    selected = target.get("selected_evidence") if isinstance(target, Mapping) else None
    if (
        isinstance(selected, Mapping)
        and selected.get("kind") == "final_center_level"
        and str(selected.get("field") or "") in {"DD", "ZD", "ZG", "GG"}
    ):
        basis += f"（{selected['field']}参考位）"
    if row.get("target_conditional_on_confirmation") is True:
        basis += "（预测，待正式确认）"
    if status != "AVAILABLE":
        reason = _target_reason_label(row.get("target_unavailable_reason"))
        return f"暂无可用结构目标：{reason}", "不可计算", basis
    price = row.get("target_price")
    space = row.get("target_space_pct")
    if price is None or price == "" or space is None or space == "":
        return "暂无可用结构目标：结构目标数据不完整", "不可计算", basis
    direction = (
        "上行空间"
        if str(row.get("target_space_direction") or "") == "UPWARD_SPACE"
        else "下行空间"
    )
    try:
        space_text = f"{float(space):.2f}%（{direction}）"
    except (TypeError, ValueError, OverflowError):
        return "暂无可用结构目标：结构目标空间无效", "不可计算", basis
    return str(price), space_text, basis


def _target_reference_price(item: Mapping[str, Any]) -> str:
    value = _flat_candidate(item).get("target_reference_price")
    return "未计算" if value is None or value == "" else str(value)


def _target_price_html(value: str) -> str:
    try:
        float(value)
    except (TypeError, ValueError, OverflowError):
        return html.escape(str(value))
    return _latin(value)


def _target_space_html(value: str) -> str:
    number, separator, label = str(value).partition("（")
    if separator and number.endswith("%"):
        return _latin(number) + "（" + html.escape(label)
    return html.escape(str(value))


def _write_candidates_csv(
    path: Path,
    candidates: Sequence[Mapping[str, Any]],
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(REPORT_FIELDS))
        writer.writeheader()
        for item in candidates:
            writer.writerow(_flat_candidate(item))
    temp.replace(path)
    return path


def _write_failures_csv(
    path: Path,
    results: Sequence[Mapping[str, Any]],
) -> Path:
    fields = (
        "symbol",
        "name",
        "reason",
        "requested_trade_date",
        "market_data_date",
        "market_data_time",
        "kline_count",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields))
        writer.writeheader()
        for result in results:
            if result.get("ok") is True:
                continue
            writer.writerow({field: result.get(field, "") for field in fields})
    temp.replace(path)
    return path


def _latin(value: Any) -> str:
    return (
        "<span class='latin' lang='en'>"
        + html.escape(str(value))
        + "</span>"
    )


def _candidate_rows(candidates: Sequence[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for item in candidates:
        target_price, target_space, target_basis = _target_display_values(item)
        reference_price = _target_reference_price(item)
        rows.append(
            "<tr>"
            f"<td>{_latin(item.get('rank', ''))}</td>"
            f"<td>{_latin(item.get('symbol', ''))}</td>"
            f"<td>{html.escape(str(item.get('name') or ''))}</td>"
            f"<td>{html.escape(str(item.get('side_label') or ''))}</td>"
            f"<td>{_latin(item.get('bsp_code', ''))} "
            f"{html.escape(str(item.get('bsp_label') or ''))}</td>"
            f"<td>{html.escape(str(item.get('candidate_bucket_label') or ''))}</td>"
             f"<td data-analysis-lane=\"{html.escape(str(item.get('analysis_lane') or ''), quote=True)}\">"
             f"{_latin(item.get('analysis_lane', ''))}</td>"
             f"<td>{_latin(item.get('analysis_state', ''))}</td>"
             f"<td>{_latin(item.get('readiness_status', ''))}</td>"
              f"<td>{_latin(item.get('first_observed_trade_date', ''))}</td>"
             f"<td>{_latin(item.get('event_time', ''))}</td>"
            f"<td>{_latin(item.get('event_price', ''))}</td>"
            f"<td>{_target_price_html(reference_price)}</td>"
            f"<td>{_target_price_html(target_price)}</td>"
            f"<td>{_target_space_html(target_space)}</td>"
            f"<td>{html.escape(target_basis)}</td>"
            "</tr>"
        )
    if not rows:
        return "<tr><td colspan='16' class='empty'>本交易日没有符合正式规则的候选。</td></tr>"
    return "".join(rows)


def _buy_daily_sections(candidates: Sequence[Mapping[str, Any]]) -> str:
    sections = []
    for code, label in (("1B", "一买"), ("3B", "三买")):
        items = [item for item in candidates if item.get("bsp_code") == code
                 and item.get("side") == "buy" and item.get("candidate_bucket") == "confirmed"]
        cards = []
        for item in items:
            row = _flat_candidate(item)
            target_price, target_space, target_basis = _target_display_values(item)
            reference_price = _target_reference_price(item)
            cards.append(f'''<article class="buy-stock" data-bsp-code="{code}">
<h3>{_latin(row['rank'])}. {html.escape(str(row['name']))} {_latin(row['symbol'])}</h3>
<p>极值定位：{_latin(row['event_time'])} / {_latin(row['event_price'])}；首次发出：{_latin(row['signal_time'] or row['confirmation_time'])}</p>
<p>信号价格：{_latin(row['signal_price'])}；分型确认：{_latin(row['fractal_confirmation_time'])}</p>
<p>本次实际检查：{_latin(row['snapshot_evaluated_at'])}；首次实际发现：{_latin(row['first_observed_at'])}</p>
<p>现价：{_latin(row['current_price'])}；距买点：{_latin(row['entry_gap_pct'])}%</p>
<p>收盘参考价：{_target_price_html(reference_price)}；结构目标价：{_target_price_html(target_price)}；距现价空间：{_target_space_html(target_space)}；取价依据：{html.escape(target_basis)}</p>
<p>买点龄：{_latin(row['event_age_bars'])} / {_latin(row['max_event_age_bars'])} 根闭合5M K线；确认龄：{_latin(row['confirmation_age_trading_minutes'])} 交易分钟</p>
<details><summary>风险边界</summary><p>失效价：{_latin(row['invalidation_price'])}；失效规则：{html.escape(str(row['invalidation_rule']))}</p></details>
</article>''')
        sections.append(f'<section data-buy-code="{code}"><h2>{label}候选 · {len(items)} 只</h2>'
                        + (''.join(cards) or '<p>本交易日没有符合条件的股票。</p>') + '</section>')
    return '<div class="buy-groups">' + ''.join(sections) + '</div>'


def _sell_signal_section(signals: Sequence[Mapping[str, Any]]) -> str:
    rows = []
    for event in signals:
        row = _flat_candidate(event)
        target_price, target_space, target_basis = _target_display_values(event)
        reference_price = _target_reference_price(event)
        rows.append('<tr>' + ''.join(f'<td>{_latin(value)}</td>' for value in (
            row['symbol'], row['name'], row['bsp_code'], row['signal_time'] or row['confirmation_time'],
            row['signal_price'], row['fractal_confirmation_time'], row['event_time'], row['event_price'],
        )) + f'<td>{_target_price_html(reference_price)}</td>'
        f'<td>{_target_price_html(target_price)}</td>'
        f'<td>{_target_space_html(target_space)}</td><td>{html.escape(target_basis)}</td></tr>')
    return ('<section data-signal-side="sell"><h2>卖点信号 · ' + str(len(rows)) + '</h2><table>'
            '<thead><tr><th>代码</th><th>名称</th><th>卖点</th><th>首次发出</th><th>信号价</th>'
            '<th>顶分型确认</th><th>极值时间</th><th>极值价格</th><th>收盘参考价</th><th>结构目标价</th>'
            '<th>距现价空间</th><th>取价依据</th></tr></thead><tbody>'
            + (''.join(rows) or '<tr><td colspan="12">本次没有符合条件的卖点。</td></tr>') + '</tbody></table></section>')


def _formal_signals_html(
    *, trade_date: str, signals: Sequence[Mapping[str, Any]]
) -> str:
    rendered: list[str] = []
    for event in signals:
        row = _flat_candidate(event)
        target_price, target_space, target_basis = _target_display_values(event)
        reference_price = _target_reference_price(event)
        rendered.append(
            "<tr>"
            f"<td>{_latin(row['rank'])}</td><td>{_latin(row['symbol'])}</td>"
            f"<td>{html.escape(str(row['name']))}</td>"
            f"<td>{html.escape(str(row['side_label']))}</td>"
            f"<td>{_latin(row['bsp_code'])} {html.escape(str(row['bsp_label']))}</td>"
            f"<td>{_latin(row['signal_time'] or row['confirmation_time'])}</td>"
            f"<td>{_latin(row['signal_price'])}</td>"
            f"<td>{_latin(row['fractal_confirmation_time'])}</td>"
            f"<td>{_latin(row['event_time'])}</td><td>{_latin(row['event_price'])}</td>"
            f"<td>{_target_price_html(reference_price)}</td>"
            f"<td>{_target_price_html(target_price)}</td><td>{_target_space_html(target_space)}</td>"
            f"<td>{html.escape(target_basis)}</td>"
            "</tr>"
        )
    rows = "".join(rendered) or '<tr><td colspan="14" class="empty">本交易日没有六类正式信号。</td></tr>'
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>六类正式买卖点 {html.escape(trade_date)}</title>
<style>
body {{ font-family: "KaiTi", "楷体", serif; margin: 24px; color: #111827; }}
.latin, code, td:nth-child(1), td:nth-child(2), td:nth-child(5) {{ font-family: "Times New Roman", serif; }}
table {{ width: 100%; border-collapse: collapse; }} th, td {{ border: 1px solid #d1d5db; padding: 6px; }}
th {{ background: #f3f4f6; }} .empty {{ text-align: center; color: #6b7280; }}
</style></head><body><h1>六类正式买卖点</h1><p>交易日：{_latin(trade_date)}；当前结构有效且在原时效内，共 {_latin(len(signals))} 条。</p>
<p>结构目标价按当前收盘价计算顺向空间，仅作缠论结构参考，不是保证收益。</p>
<table><thead><tr><th>序号</th><th>代码</th><th>名称</th><th>方向</th><th>买卖点</th>
<th>首次发出</th><th>信号价</th><th>分型确认</th><th>结构端点</th><th>端点价格</th>
<th>收盘参考价</th><th>结构目标价</th><th>距现价空间</th><th>取价依据</th></tr></thead>
<tbody>{rows}</tbody></table></body></html>'''


def _six_class_sections(scan: Mapping[str, Any]) -> str:
    """Show complete prediction and formal lists as distinct report sections."""
    labels = {"1B": "一买", "2B": "二买", "3B": "三买", "1S": "一卖", "2S": "二卖", "3S": "三卖"}
    predictions = list(scan.get("prediction_signals") or [])
    formal = list(scan.get("formal_signals") or [])
    reasons = {code: Counter() for code in labels}
    ended = Counter()
    notes = {
        "prior_formal_first_anchor_missing": "缺少可验证的一买或一卖锚点",
        "third_authoritative_first_return_not_unique_or_outside_failed": "首次回抽不唯一，或未守住中枢外侧",
        "second_current_first_return_not_unique_or_extreme_broken": "首次回抽不唯一，或已破一类极值",
        "outer_upstream_source_unconfirmed": "外层前序来源尚未确认",
        "outer_two_separated_centers_missing": "外层缺少两个同向分离中枢",
        "outer_full_current_front_v40_candidate_rejected": "外层当前结构未通过硬门",
        "outer_current_front_role_not_hard_clean": "外层角色结构未通过硬门",
        "outer_complete_A_C_not_divergent": "外层进入与离开走势尚未背驰",
        "internal_front_terminal_fractal_missing": "同一末端尚未形成已确认底或顶分型",
        "internal_front_upstream_stroke_unconfirmed": "内部前序笔尚未确认",
        "internal_front_stroke_members_not_contiguous": "内部笔来源尚不连续",
        "internal_front_two_separated_centers_missing": "内部尚缺两个分离中枢",
        "internal_front_complete_A_C_not_divergent": "内部进入与离开走势尚未背驰",
        "internal_front_full_v40_candidate_rejected": "内部完整结构尚未通过硬门",
        "internal_front_terminal_stroke_not_new_extreme": "内部末笔尚非方向极值",
        "formal_signal_ledger_registration_pending": "等待正式信号登记与资格核验",
        "INTERNAL_TERMINATION_PENDING": "结构已成立，内部结束或分型待确认",
        "FORMAL_REGISTRATION_PENDING": "内部证明已具备，正式登记待核验",
    }
    def note(value: Any) -> str:
        return notes.get(str(value), str(value))
    for result in scan.get("results") or []:
        if result.get("ok") is not True:
            continue
        payload = result.get("l0_signal_bundle") or {}
        per_code = ((payload.get("diagnostics") or {}).get("prediction_diagnostics") or {}).get("per_code") or {}
        for code in labels:
            reasons[code].update((per_code.get(code) or {}).get("rejections") or {})
        ended.update(event.get("state") for event in payload.get("ended_predictions") or [])
    count_rows = []
    for code, label in labels.items():
        detail = "；".join(f"{note(reason)} ({count})" for reason, count in reasons[code].most_common(3)) or "无额外拒绝记录"
        count_rows.append(f'<tr data-six-class="{code}"><td>{_latin(code)} {label}</td>'
            f'<td>{sum(event.get("bsp_code") == code for event in predictions)}</td>'
            f'<td>{sum(event.get("bsp_code") == code for event in formal)}</td>'
            f'<td>{html.escape(detail)}</td></tr>')
    prediction_rows = []
    for event in predictions:
        missing = event.get("missing_confirmation") or []
        missing_text = "；".join(note(value) for value in missing) if isinstance(missing, list) else note(missing)
        stage = event.get("prediction_readiness") or event.get("prediction_stage") or "结构成立，等待确认"
        target_price, target_space, target_basis = _target_display_values(event)
        reference_price = _target_reference_price(event)
        leading = (event.get("symbol"), event.get("name"), event.get("bsp_code"), note(stage),
                   event.get("event_time"), event.get("event_price"))
        trailing = (event.get("event_age_bars"), event.get("first_seen_market_time"), missing_text)
        prediction_rows.append(
            '<tr>' + ''.join(f'<td>{_latin(value)}</td>' for value in leading)
            + f'<td>{_target_price_html(reference_price)}</td>'
            + f'<td>{_target_price_html(target_price)}</td>'
            + f'<td>{_target_space_html(target_space)}</td>'
            + f'<td>{html.escape(target_basis)}</td>'
            + ''.join(f'<td>{_latin(value)}</td>' for value in trailing) + '</tr>'
        )
    formal_rows = []
    for event in formal:
        target_price, target_space, target_basis = _target_display_values(event)
        reference_price = _target_reference_price(event)
        values = (event.get("symbol"), event.get("name"), event.get("bsp_code"),
                  event.get("signal_time") or event.get("confirmation_time"), event.get("signal_price"),
                  event.get("event_time"), event.get("event_price"))
        formal_rows.append(
            '<tr>' + ''.join(f'<td>{_latin(value)}</td>' for value in values)
            + f'<td>{_target_price_html(reference_price)}</td>'
            + f'<td>{_target_price_html(target_price)}</td>'
            + f'<td>{_target_space_html(target_space)}</td>'
            + f'<td>{html.escape(target_basis)}</td></tr>'
        )
    prediction_body = ''.join(prediction_rows) or '<tr><td colspan="13">本次没有通过类型结构门的预测；请结合上表缺证据原因及下方普通观察记录。</td></tr>'
    formal_body = ''.join(formal_rows) or '<tr><td colspan="11">本次没有符合全部正式确认条件的信号；这不抹去预测与普通观察结果。</td></tr>'
    rendered = ('<section data-six-class-summary><h2>六类预测与正式确认总览</h2>'
        '<p>两组结果分别计数，不受主推荐前N名或旧WATCH条数限制。预测仍可撤销，不代表完成或正式确认。'
        '三类边界接触沿用正式规则；二类缺少可验证一类锚点时只记拒绝原因。'
        '结构目标价按当前收盘价计算顺向空间，只是结构参考，不是保证收益；预测目标须待正式确认。'
        '</p><table><tr><th>类型</th><th>有效预测</th><th>正式确认</th><th>预测未入选的主要原因（可重叠）</th></tr>'
        + ''.join(count_rows) + '</table></section>'
        + f'<section data-six-class-predictions><h2>预测候选 · {len(predictions)} 条（未正式确认）</h2>'
        '<p><a href="daily_predictions.csv">完整预测CSV</a> · <a href="daily_predictions.json">完整预测JSON及证据</a></p>'
        '<table><tr><th>股票</th><th>名称</th><th>预测类型</th><th>阶段</th><th>端点时间</th><th>端点价格</th>'
        '<th>收盘参考价</th><th>结构目标价</th><th>距现价空间</th><th>取价依据</th>'
        '<th>距今K线</th><th>首次处理行情截止</th><th>尚缺确认</th></tr>'
        + prediction_body + '</table></section>'
        + f'<section data-six-class-formal><h2>正式确认 · {len(formal)} 条</h2>'
        '<p><a href="daily_formal_signals.csv">完整正式信号CSV</a> · <a href="daily_formal_signals.json">完整正式信号JSON</a></p>'
        '<table><tr><th>股票</th><th>名称</th><th>类型</th><th>实际发出时间</th><th>信号价格</th>'
        '<th>结构端点时间</th><th>端点价格</th><th>收盘参考价</th><th>结构目标价</th><th>距现价空间</th><th>取价依据</th></tr>'
        + formal_body + '</table></section>'
        + '<p>本次已结束预测状态：' + html.escape(json.dumps(ended, ensure_ascii=False)) + '</p>')
    # The supervisor validates the existing canonical candidate/sell tables.
    # Keep these additional independent lists in semantic grid markup so
    # they do not become unbound rows in those formal publication tables.
    rendered = rendered.replace('<table>', '<div class="six-grid" role="table">')
    rendered = rendered.replace('</table>', '</div>')
    rendered = rendered.replace('<tr>', '<div class="six-row" role="row">')
    rendered = rendered.replace('<tr data-six-class=', '<div class="six-row" role="row" data-six-class=')
    rendered = rendered.replace('</tr>', '</div>')
    rendered = rendered.replace('<th>', '<span class="six-header" role="columnheader">').replace('</th>', '</span>')
    rendered = rendered.replace('<td colspan="13">', '<span class="six-empty" role="cell">')
    rendered = rendered.replace('<td colspan="11">', '<span class="six-empty" role="cell">')
    return rendered.replace('<td>', '<span role="cell">').replace('</td>', '</span>')


def _build_html(
    *,
    trade_date: str,
    scan: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
) -> str:
    counts = dict(scan.get("counts") or {})
    lane_counts = dict(scan.get("analysis_lane_counts") or {})
    coverage = dict(scan.get("coverage") or {})
    scan_meta = scan.get("meta") if isinstance(scan.get("meta"), Mapping) else {}
    result_cutoffs = sorted({
        str(row["market_data_time"])
        for row in scan.get("results") or []
        if isinstance(row, Mapping) and row.get("ok") is True and row.get("market_data_time")
    })
    result_cutoff = (
        result_cutoffs[0] if len(result_cutoffs) == 1
        else f"{result_cutoffs[0]} 至 {result_cutoffs[-1]}（逐股截止不同）" if result_cutoffs
        else "未记录"
    )
    market_cutoff = (
        scan.get("market_data_time")
        or scan.get("market_as_of")
        or scan_meta.get("market_data_time")
        or scan_meta.get("market_as_of")
        or result_cutoff
    )
    target_enrichment = (
        scan.get("target_enrichment")
        if isinstance(scan.get("target_enrichment"), Mapping)
        else None
    )
    enrichment_note = (
        "<div class='warning' data-target-enrichment>本页基于已保存的 "
        + html.escape(str(target_enrichment.get("source_trade_date") or "未知交易日"))
        + " 信号补算结构目标，未重新扫描行情。</div>"
        if target_enrichment is not None
        else ""
    )
    historical_lanes = {"historical_morphology", "historical", "retrospective_bootstrap"}
    zone_defs = (
        ("historical_confirmed_buy", "historical confirmed buy"),
        ("historical_confirmed_sell", "historical confirmed sell"),
        ("current_confirmed_buy", "current confirmed buy"),
        ("current_confirmed_sell", "current confirmed sell"),
        ("current_watch_buy", "current watch buy"),
        ("current_watch_sell", "current watch sell"),
    )
    zone_counts = {name: 0 for name, _ in zone_defs}
    for candidate in candidates:
        lane = str(candidate.get("analysis_lane") or "").strip().lower()
        side = str(candidate.get("side") or "").strip().lower()
        bucket = str(candidate.get("candidate_bucket") or "watch").strip().lower()
        if lane in historical_lanes:
            zone = f"historical_confirmed_{side}"
        elif lane in {"current", "current_growth", "current_realtime", "current_prewatch", "causal", "online"}:
            zone = f"current_{bucket}_{side}"
        else:
            continue
        if zone in zone_counts:
            zone_counts[zone] += 1
    zone_sections = "".join(
        f'<section class="report-zone" data-zone="{html.escape(identifier, quote=True)}"><h2>{html.escape(label)}</h2><p>{zone_counts[identifier]}</p></section>'
        for identifier, label in zone_defs
    )
    recommendation_level = str(scan.get("recommendation_level") or "").upper()
    buy_daily = recommendation_level == "L0" and set(scan.get("include_bsp_codes") or []) == {"1B", "3B"}
    l1_buy_daily = recommendation_level == "L1"
    buy_sections = _buy_daily_sections(candidates) if buy_daily else ""
    six_class = "prediction_signals" in scan
    title = ("沪深A股L1确认与临近确认买点" if l1_buy_daily else
             "沪深A股六类预测与正式确认" if six_class else
             "沪深A股每日一买、三买候选" if buy_daily else "沪深A股正式缠论买卖点扫描")
    warning = ("使用闭合5分钟K线及锁定V40的L0结构。一买、一卖在外层走势背驰、末段内部完整笔走势背驰及末端分型同时成立时发出；三买、三卖沿用各自结构条件。信号首次发出时间与极值定位价格分别显示，48根时效和失效条件保持。"
               if buy_daily else "本报告是正式规则事件与可撤销尾部观察的筛选，不是自动下单信号。历史二买/二卖按形态确认，不要求区间套；当下二买/二卖仍须实时一类锚点和区间套确认，单次每日快照不回填实时锚点。")
    if six_class:
        warning = ("使用闭合5分钟K线和当前正式结构规则。预测表示类型结构已成立、仍缺内部结束或末端分型等确认；"
                   "正式信号保留各自全部证明。两份清单独立展示，不把普通底部观察当成预测买点。"
                   "本次是截至收盘的快照，首次发现记录本次实际处理时刻；不回填历史首次可知时间。"
                   "结构目标价以本次收盘价为基准，只是缠论结构参考，不是保证收益；预测目标以正式确认为条件。")
    if l1_buy_daily:
        warning = ("使用闭合5分钟K线和当前V66正式结构规则。正式买点必须同时通过L1外层形态、"
                   "L0末段定位及笔级区间套完整证明；临近确认只保留其他条件均已通过、"
                   "唯一缺底分型或有明确证据表明唯一缺正式登记的买点。普通观察和缺少结构证明的预测不进入清单。"
                   "结构目标价以本次收盘价为基准，只是缠论结构参考，不是保证收益；临近确认目标以正式确认为条件。")
    if dict(scan.get("coverage_gate") or {}).get("publication_policy") == "successful_stocks":
        warning += (" 本报告仅列分析通过的股票；全池成功率和失败比例不限制发布，"
                    "失败股票保留在明细中，不进入预测或正式信号清单。")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} {html.escape(trade_date)}</title>
<style>
body {{ font-family: "KaiTi", "楷体", serif; margin: 28px; color: #1f2937; background: #f7f8fa; }}
.latin {{ font-family: "Times New Roman", serif; }}
h1, h2 {{ margin: 0 0 12px; }}
.meta, .warning {{ padding: 12px 16px; background: white; border-left: 4px solid #334155; margin: 12px 0; }}
.warning {{ border-left-color: #b45309; background: #fff7ed; }}
.cards {{ display: flex; gap: 12px; flex-wrap: wrap; margin: 16px 0; }}
.card {{ background: white; padding: 12px 16px; min-width: 145px; border: 1px solid #e5e7eb; }}
.report-zones {{ display: grid; grid-template-columns: repeat(3, minmax(160px, 1fr)); gap: 10px; margin: 16px 0; }}
.report-zone {{ background: white; border: 1px solid #e5e7eb; padding: 10px 14px; }}
.report-zone h2 {{ font-size: 1rem; margin: 0 0 6px; font-family: "Times New Roman", serif; }}
.report-zone p {{ margin: 0; font-family: "Times New Roman", serif; }}
table {{ width: 100%; border-collapse: collapse; background: white; }}
th, td {{ border: 1px solid #d1d5db; padding: 8px; text-align: left; vertical-align: top; }}
th {{ background: #e8edf3; }}
.six-grid {{ overflow-x:auto; background:white; border:1px solid #d1d5db; margin:16px 0; }}
.six-row {{ display:grid; grid-template-columns:repeat(4,minmax(120px,1fr)); min-width:750px; }}
[data-six-class-predictions] .six-row {{ grid-template-columns:repeat(13,minmax(110px,1fr)); min-width:1700px; }}
[data-six-class-formal] .six-row {{ grid-template-columns:repeat(11,minmax(110px,1fr)); min-width:1450px; }}
.six-row > span {{ padding:8px; border-bottom:1px solid #d1d5db; overflow-wrap:anywhere; }}
.six-header {{ background:#e8edf3; font-weight:bold; }} .six-empty {{ grid-column:1/-1; }}
.empty {{ text-align: center; color: #64748b; }}
.buy-groups {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:20px; margin:24px 0; }}
.buy-groups section {{ background:white; border:1px solid #d1d5db; padding:18px; }}
.buy-stock {{ border-top:1px solid #d1d5db; padding:10px 0; line-height:1.7; }}
.failure-list {{ list-style:none; margin:10px 0; padding:0; max-height:480px; overflow:auto; }}
.failure-list li {{ display:grid; grid-template-columns:minmax(110px,160px) minmax(120px,220px) 1fr; gap:10px; padding:7px 8px; border-bottom:1px solid #e5e7eb; }}
</style>
</head>
<body>
<h1>{title}</h1>
<div class="meta">
交易日：{_latin(trade_date)}｜正式结构引擎：{_latin(scan.get("official_engine", ""))}
｜规则版本：{_latin(scan.get("bsp_rules_revision", ""))}
｜结构规则：{_latin((scan.get("run_revision") or {}).get("rule_version", ""))}
｜运行指纹：{_latin((scan.get("run_revision") or {}).get("run_revision_id", ""))}
｜行情截止：{_latin(market_cutoff)}
</div>
{enrichment_note}
<div class="warning">
{warning}
</div>
<p><a href="daily_buy_charts.html">打开每日买点图册，查看整体线段与线段内部结构</a></p>
<div class="cards">
<div class="card">扫描股票<br>{_latin(scan.get("stock_count", 0))}</div>
<div class="card">成功 / 失败<br>{_latin(scan.get("success_count", 0))} / {_latin(scan.get("failure_count", 0))}</div>
{('<div class="card">发布范围<br>部分分析结果</div>') if scan.get('failure_count') and dict(scan.get('coverage_gate') or {}).get('publication_policy') == 'successful_stocks' else ''}
{('<div class="card">六类有效预测<br>' + _latin(len(scan.get('prediction_signals') or [])) + '</div><div class="card">六类正式确认<br>' + _latin(len(scan.get('formal_signals') or [])) + '</div>') if six_class else ''}
<div class="card">历史形态 / 当下生长<br>{_latin(lane_counts.get("historical_morphology", 0))} / {_latin(lane_counts.get("current_growth", 0))}</div>
<div class="card">观察 / 预观察<br>{_latin(lane_counts.get("watch", 0))} / {_latin(lane_counts.get("prewatch", 0))}</div>
<div class="card">买点确认 / 观察<br>{_latin(counts.get("buy_confirmed", 0))} / {_latin(counts.get("buy_watch", 0))}</div>
<div class="card">卖点确认 / 观察<br>{_latin(counts.get("sell_confirmed", 0))} / {_latin(counts.get("sell_watch", 0))}</div>
</div>
{_failure_section(scan)}
{_six_class_sections(scan) if six_class else ''}
{buy_sections if buy_daily else '<div class="report-zones">' + zone_sections + '</div>'}
{_l0_daily_diagnostics(scan) if buy_daily else ''}
{_l0_end_observations(scan) if buy_daily or six_class else ''}
{_sell_signal_section(scan.get('sell_signals') or [])}
{'<details><summary>查看完整事件字段</summary>' if buy_daily else ''}
<table>
<thead><tr>
<th>排名</th><th>代码</th><th>名称</th><th>方向</th><th>买卖点</th>
    <th>候选状态</th><th>分析通道</th><th>分析状态</th><th>就绪状态</th><th>首次观察交易日</th><th>事件时间</th><th>事件价</th><th>收盘参考价</th>
    <th>结构目标价</th><th>距现价空间</th><th>取价依据</th>
</tr></thead>
<tbody>{_candidate_rows(candidates)}</tbody>
</table>
{'</details>' if buy_daily else ''}
</body>
</html>
"""


def _failure_section(scan: Mapping[str, Any]) -> str:
    failures = [row for row in scan.get("results") or [] if isinstance(row, Mapping) and row.get("ok") is not True]
    if not failures:
        return ""
    items = "".join(
        "<li><span>" + _latin(row.get("symbol", "")) + "</span><span>"
        + html.escape(str(row.get("name") or "")) + "</span><span>"
        + html.escape(str(row.get("reason") or "")) + "</span></li>"
        for row in failures
    )
    return (f'<details><summary>分析失败 {len(failures)} 只（未纳入信号）</summary>'
            '<p><a href="scan_failures.csv">下载失败明细 CSV</a></p>'
            '<p>代码｜名称｜失败原因</p>'
            f'<ul class="failure-list" data-failure-count="{len(failures)}">{items}</ul></details>')


def _l0_daily_diagnostics(scan: Mapping[str, Any]) -> str:
    summary = scan.get("l0_screening_summary") or {}
    by_code = summary.get("by_code") or {}
    if not by_code:
        return ""
    labels = {"invalidated": "价格失效", "expired": "确认过期", "structural_rejected": "荐股结构条件不符",
              "confirmation_unverified": "买点确认证据不足",
              "historical_only": "仅历史形态", "replay_only": "仅隔离回放",
              "aged_out": "买点超过48根", "price_too_far": "距买点过远", "eligible": "当日可用"}
    blocks = []
    for code, label in (("1B", "一买"), ("3B", "三买")):
        facts = by_code.get(code) or {}
        counts = "；".join(f"{html.escape(labels.get(key, key))} {_latin(count)}"
                           for key, count in (facts.get("status_counts") or {}).items()) or "无历史事件"
        reasons = "；".join(f"{_latin(key)} {_latin(count)}"
                            for key, count in (facts.get("exclusion_reason_counts") or {}).items())
        observations = facts.get("forming_observations") or []
        internal_counts = facts.get("internal_divergence_status_counts") or {}
        internal_labels = {"INSUFFICIENT_EVIDENCE": "内部证据不足"}
        internal_text = "；".join(f"{html.escape(internal_labels.get(key, key))} {_latin(count)}"
                                  for key, count in internal_counts.items())
        internal_paragraph = f"<p>{internal_text}</p>" if internal_text else ""
        stage_text = "；".join(f"{_latin(key)} {_latin(count)}"
                                for key, count in (facts.get("stage_counts") or {}).items())
        early_reasons = "；".join(f"{_latin(key)} {_latin(count)}"
                                  for key, count in (facts.get("preconfirmation_reason_counts") or {}).items())
        cards = "".join(
            f"<article><h3>{html.escape(str(event.get('name') or ''))} {_latin(event.get('symbol', ''))}</h3>"
            f"<p>价格事件：{_latin(event.get('event_time'))} / {_latin(event.get('event_price'))}；结构确认：尚未完成</p>"
            f"<p>行情截止：{_latin(event.get('market_as_of'))}；本次实际检查：{_latin(event.get('snapshot_evaluated_at'))}</p></article>"
            for event in observations)
        observation_text = (f"形成中观察 {_latin(len(observations))} 只" if facts.get("forming_observation_supported")
                            else "形成中观察通道尚未覆盖三买，不能将其解释为零形态")
        blocks.append(f"<section data-l0-screening='{code}'><h3>{label}识别事件 · {_latin(facts.get('historical_morphology_count', 0))} 个</h3>"
                      f"{internal_paragraph}"
                      f"<p>阶段计数：{stage_text or '未记录'}</p>"
                      f"<p>买点确认前拒绝 {_latin(facts.get('unconfirmed_event_count', 0))} 个：{early_reasons or '无'}</p>"
                      f"<p>{counts}；在完成证明端点已超过48根：{_latin(facts.get('aged_out_at_completion_evidence_count', 0))}</p><details><summary>全部排除原因（可重叠）</summary><p>{reasons or '无'}</p></details>"
                      f"<h3>{observation_text}</h3>{cards}</section>")
    return ("<section class='meta'><h2>L0筛选说明与形成中观察</h2>"
            "<p>买点确认、走势完成与首次实际发现分开记录，均绑定同一V40来源。价格事件超过48根闭合5分钟K线仍排除；迟来的确认不能重置买点年龄。"
            "确认有效期按闭合5分钟交易K线计算，休市时间不计入。首次发现只记录程序实际处理时点，不倒填历史首次可知时间。"
            "一买须同时通过外部趋势背驰、同一父段完整内部趋势背驰和末端闭合分型；二、三类须保留各自结构资格并通过回抽内部结束证明和末端闭合分型。正式信号不等待原生线段或整段走势完成；固定末三笔不能替代完整证明。"
            "历史形态、形成中观察和未确认来源不进入推荐清单；原有结构硬门、失效边界与价格年龄限制保留。</p>"
            + "".join(blocks) + "</section>")


def _l0_end_observations(scan: Mapping[str, Any]) -> str:
    summary = scan.get("l0_end_observation_summary") or {}
    stages = {"END_CANDIDATE": "候选底点", "BOTTOM_FRACTAL": "底分型已形成",
              "BREAKOUT": "已突破反弹高点", "RETEST_HOLDS": "回踩守住突破位"}
    counts = "；".join(f"{label} {_latin((summary.get('stage_counts') or {}).get(key, 0))}"
                       for key, label in stages.items())
    cards = "".join(
        f"<article><h3>{html.escape(str(event.get('name') or ''))} {_latin(event.get('symbol'))} · "
        f"{html.escape(stages.get(event.get('stage'), str(event.get('stage') or '')))}</h3>"
        f"<p>候选底点：{_latin(event.get('event_time'))} / {_latin(event.get('event_price'))}；"
        f"冻结突破位：{_latin(event.get('breakout_price'))}</p>"
        f"<p>首次实际发现：{_latin(event.get('first_seen_at'))}；首次处理行情截止："
        f"{_latin(event.get('first_seen_market_time'))}；闭合K线年龄：{_latin(event.get('event_age_bars'))}</p>"
        f"<p>整段分析覆盖 {_latin((event.get('whole_segment_stroke_analysis') or {}).get('stroke_count', 0))} 笔；"
        f"局部末三笔：{_latin((event.get('stroke_exhaustion') or {}).get('status'))}；严格内部背驰：证据不足。</p>"
        f"<details><summary>整段全部笔与力度序列</summary><pre class='latin' style='white-space:pre-wrap'>{html.escape(json.dumps(event.get('whole_segment_stroke_analysis') or {}, ensure_ascii=False, indent=2))}</pre></details></article>"
        for event in summary.get("events") or [])
    ended = "".join(f"<p>{_latin(e.get('symbol'))} {_latin(e.get('state'))}："
                     f"{_latin(e.get('reason'))}；原底点 {_latin(e.get('event_price'))}</p>"
                     for e in summary.get("ended_events") or [])
    predictions = "".join(
        f"<p>{_latin(e.get('symbol'))}：{_latin(e.get('event_time'))} / {_latin(e.get('event_price'))}；"
        f"进入段 {_latin((e.get('divergence_prediction') or {}).get('entry_leg', {}).get('idx'))}，"
        f"离开段 {_latin((e.get('divergence_prediction') or {}).get('exit_leg', {}).get('idx'))}；"
        "比较整段力度，走势完成及严格内部结构仍缺证据。</p>" for e in summary.get("divergence_predictions") or [])
    native_ends = "".join(
        f"<p>{_latin(e.get('symbol'))} / Rust段 {_latin(e.get('native_segment_idx'))}："
        f"{'当前特征序列结束已确认' if e.get('confirmed') else '当前未确认'}；"
        f"证据 {_latin(e.get('feature_sequence_case') or ', '.join(e.get('reasons') or []))}；"
        f"本次处理时刻 {_latin(e.get('observed_at'))}；V40走势状态 {_latin(e.get('v33_completion_state'))}</p>"
        for e in summary.get("segment_end_evidence") or [])
    internal = "".join(
        f"<article><h3>{_latin(e.get('symbol'))} · "
        "笔内末端MACD面积背驰预警（未确认）</h3>"
        f"<p>外层V40趋势进入段 {_latin((e.get('outer_divergence_evidence') or {}).get('entry_leg', {}).get('idx'))}；"
        f"外层末端C/离开段 {_latin((e.get('outer_divergence_evidence') or {}).get('exit_leg', {}).get('idx'))}；"
        f"绑定根 {_latin((e.get('outer_divergence_evidence') or {}).get('critical_leg', {}).get('root_l0_segment_indices'))}；"
        f"外层端点 {_latin((e.get('outer_divergence_evidence') or {}).get('event_time'))} / "
        f"{_latin((e.get('outer_divergence_evidence') or {}).get('event_price'))}。</p>"
        f"<p>全部内部笔 {_latin((e.get('prediction_evidence') or {}).get('source_stroke_count'))}；"
        f"最近已闭合枢间走势 {_latin((e.get('prediction_evidence') or {}).get('entry_interval', {}).get('native_stroke_indices'))}；"
        f"当前末端走势 {_latin((e.get('prediction_evidence') or {}).get('leave_interval', {}).get('native_stroke_indices'))}；"
        f"背驰＋已确认底分型首次提示 {_latin(e.get('first_seen_market_time'))}；"
        f"提示当根收盘价 {_latin(e.get('first_seen_signal_price'))}；候选底点 {_latin(e.get('candidate_low'))}；"
        f"首次实际处理 {_latin(e.get('first_seen_at'))}。</p>"
        "<p>成功概率：未知；已实现盈亏比：未知；真实交易成本：未知。该笔元素模型未经代表性样本校准，不能视为已确认一买。</p>"
        f"<details><summary>父段笔中枢、历史枢间比较及当前末端力度证据</summary><pre class='latin' style='white-space:pre-wrap'>"
        f"{html.escape(json.dumps(e.get('prediction_evidence') or {}, ensure_ascii=False, indent=2))}</pre></details></article>"
        for e in summary.get("prediction_candidates") or [])
    internal_ended = "".join(f"<p>{_latin(e.get('symbol'))} {_latin(e.get('state'))}：{_latin(e.get('reason'))}</p>"
                             for e in summary.get("ended_predictions") or [])
    return ("<section class='meta' data-l0-end-observer><h2>L0末段内部分析与结束证据（非已确认一买）</h2>"
            "<p>沿用同一权威链、Rust全部内部笔与实际特征序列。整段力度分析、结构背驰预判和线段结束确认分别输出。"
            "本观察通道的候选底点、分型、突破、回踩未包含完整的分类结构证明，不能直接当作正式买卖点；已通过各自结构、内部结束及末端分型证明的正式信号在独立清单显示。"
            "闭合价格突破冻结反弹高点后，后续K线触及该位且收盘守住才算回踩；"
            "创新低撤销，超过48根闭合K线过期。首次发现记录实际处理时钟，历史证据时间不回填为发现时间。"
            "Rust结束确认使用其实际特征序列分型与缺口反向证明，是当前快照事实，后续撤回须记录；不替代V40走势完成证明。"
            "每日入口只在每日快照时观察；逐前缀验收属于隔离回放，不声称当时实盘已经发现。</p>"
            f"<h3>整段内部笔及局部衰竭观察</h3><p>{counts}</p>{cards}{ended}"
            f"<h3>父段笔中枢末端预警 · {_latin(summary.get('internal_prediction_count', 0))}（未确认）</h3>"
            "<p>公开预判依次要求：外层V40权威向下趋势背驰、同一原生L0父段当前末端相对最近枢间走势的MACD面积下降、当前已确认底分型。"
            "外层owner、进入段、离开段、来源根、端点时价和处理截止必须与当前权威报告及Rust原生段精确绑定；任一证据变化即撤销。"
            "内部分析只使用当前时点归属该父段的笔；固定ZD/ZG笔中枢不受DD/GG或中枢升级条件否决。"
            "历史枢间面积下降与当前末端预警分别输出；内部笔模型不改变外部权威链或正式L0-L4规则。"
            "创新低撤销，年龄超过48根过期。离线评估按原生起点去重、次根开盘入场情景、T+1、独立持仓期限及显式成本假设计算。"
            "少于30个完成独立事件不发布统计胜率或盈亏比；30只是展示门槛，不代表概率已校准。</p>"
            f"{internal}{internal_ended}"
            f"<h3>V40结构背驰预判 · {_latin(len(summary.get('divergence_predictions') or []))}</h3>{predictions}"
            f"<h3>Rust特征序列结束证据 · 当前确认 {_latin(summary.get('current_native_end_confirmed_count', 0))}</h3>{native_ends}</section>")


def write_daily_reports(
    *,
    scan: Mapping[str, Any],
    output_dir: str | Path,
    trade_date: str,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    root = Path(output_dir)
    # Callers may pass either a dated parent or the per-day directory.  Avoid
    # silently producing ``.../<date>/<date>/`` in the latter case.
    if str(trade_date) not in root.parts:
        root = root / str(trade_date)
    root.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    historical_lanes = {"historical_morphology", "historical", "retrospective_bootstrap"}
    candidates = [
        dict(item)
        for item in (scan.get("candidates") or [])
        if isinstance(item, Mapping)
        and (
            str(item.get("side") or "").lower() != "sell"
            or held_sell_candidate_verified(item)
        )
        and (
            str(item.get("analysis_lane") or "").strip().lower() not in historical_lanes
            or str(item.get("first_observed_trade_date") or "") == str(trade_date)
            # L0 snapshot eligibility is decided upstream.  The daily entry
            # has no historical discovery ledger, so do not invent a date or
            # discard an eligible stock candidate because that date is unknown.
            or (
                str(scan.get("recommendation_level") or "").upper() == "L0"
                and str(item.get("target_level") or "").upper() == "L0"
                and item.get("recommendation_basis") == "authoritative_l0_movement_centers"
                and item.get("candidate_bucket") == "confirmed"
            )
        )
    ]
    results = [
        dict(item)
        for item in (scan.get("results") or [])
        if isinstance(item, Mapping)
    ]
    sell_signals = [
        dict(item)
        for item in scan.get("sell_signals") or []
        if isinstance(item, Mapping) and held_sell_candidate_verified(item)
    ]
    formal_signals = [
        dict(item) for item in scan.get("formal_signals") or []
        if isinstance(item, Mapping)
        and (
            str(item.get("side") or "").lower() != "sell"
            or held_sell_candidate_verified(item)
        )
    ]
    predictions = [dict(item) for item in scan.get("prediction_signals") or []
                   if isinstance(item, Mapping)
                   and (
                       str(item.get("side") or "").lower() != "sell"
                       or held_sell_candidate_verified(item)
                   )]
    if not formal_signals:
        # Compatibility for older callers: keep the independent artifact, but
        # only project independently verified formal signals from supplied rows.
        from .l1_daily_signals import l1_formal_candidate_verified

        seen: set[str] = set()
        for item in [*candidates, *sell_signals]:
            event_id = str(item.get("event_id") or "")
            if (
                event_id and event_id not in seen
                and (
                    (
                        item.get("signal_kind") == "divergence_fractal"
                        and item.get("signal_confirmed") is True
                        and item.get("formal_bsp") is True
                    )
                    or l1_formal_candidate_verified(item)
                )
            ):
                seen.add(event_id)
                formal_signals.append(dict(item))
    candidate_payload = {
        "schema_version": "a_share_official_bsp_candidates_v2",
        "generated_at": generated_at,
        "trade_date": str(trade_date),
        "official_engine": str(scan.get("official_engine") or ""),
        "bsp_rules_revision": str(scan.get("bsp_rules_revision") or ""),
        "recommendation_level": scan.get("recommendation_level"),
        "include_bsp_codes": scan.get("include_bsp_codes"),
        "coverage": dict(scan.get("coverage") or {}),
        "analysis_lane_counts": dict(
            scan.get("analysis_lane_counts") or {}
        ),
        "counts": dict(scan.get("counts") or {}),
        "l0_screening_summary": dict(scan.get("l0_screening_summary") or {}),
        "l0_end_observation_summary": dict(scan.get("l0_end_observation_summary") or {}),
        "candidates": candidates,
        "sell_signals": sell_signals,
        "predictions": predictions,
        "prediction_counts": dict(scan.get("prediction_counts") or {}),
    }
    summary = {
        key: value
        for key, value in dict(scan).items()
        if key not in {"candidates", "results"}
    }
    summary["generated_at"] = generated_at
    summary["meta"] = dict(meta or {})

    json_path = _json(root / "daily_candidates.json", candidate_payload)
    csv_path = _write_candidates_csv(root / "daily_candidates.csv", candidates)
    sell_json_path = _json(root / "daily_sell_signals.json", {
        "schema_version": "a_share_sell_signals_v1", "trade_date": str(trade_date),
        "generated_at": generated_at, "signals": sell_signals,
    })
    sell_csv_path = _write_candidates_csv(root / "daily_sell_signals.csv", sell_signals)
    formal_signals_json_path = _json(root / "daily_formal_signals.json", {
        "schema_version": "a_share_six_class_formal_signals_v1",
        "trade_date": str(trade_date), "generated_at": generated_at,
        "signals": formal_signals,
    })
    formal_signals_csv_path = _write_candidates_csv(
        root / "daily_formal_signals.csv", formal_signals
    )
    predictions_json_path = _json(root / "daily_predictions.json", {
        "schema_version": "a_share_six_class_prediction_report_v1", "trade_date": str(trade_date),
        "generated_at": generated_at, "counts": dict(scan.get("prediction_counts") or {}),
        "predictions": predictions,
        "ended_predictions": [dict(event, symbol=result.get("symbol"), name=result.get("name"))
            for result in results if result.get("ok") is True
            for event in (result.get("l0_signal_bundle") or {}).get("ended_predictions") or []],
        "diagnostics": {str(result.get("symbol")): ((result.get("l0_signal_bundle") or {}).get("diagnostics") or {}).get("prediction_diagnostics") or {}
            for result in results if result.get("ok") is True},
    })
    predictions_csv_path = _write_candidates_csv(root / "daily_predictions.csv", predictions)
    formal_signals_html_path = _atomic_write_text(
        root / "daily_formal_signals.html",
        _formal_signals_html(trade_date=str(trade_date), signals=formal_signals),
        encoding="utf-8",
    )
    buy_charts_path = _atomic_write_text(
        root / "daily_buy_charts.html",
        render_buy_chart_report(trade_date=str(trade_date), scan=scan),
        encoding="utf-8",
    )
    html_path = _atomic_write_text(
        root / "daily_candidates.html",
        _build_html(
            trade_date=str(trade_date),
            scan=scan,
            candidates=candidates,
        ),
        encoding="utf-8",
    )
    summary_path = _json(root / "scan_summary.json", summary)
    results_path = _json(root / "scan_results.json", results)
    failures_path = _write_failures_csv(root / "scan_failures.csv", results)
    return {
        "json": str(json_path),
        "csv": str(csv_path),
        "html": str(html_path),
        "summary": str(summary_path),
        "results": str(results_path),
        "failures": str(failures_path),
        "sell_json": str(sell_json_path),
        "sell_csv": str(sell_csv_path),
        "formal_signals_json": str(formal_signals_json_path),
        "formal_signals_csv": str(formal_signals_csv_path),
        "formal_signals_html": str(formal_signals_html_path),
        "predictions_json": str(predictions_json_path),
        "predictions_csv": str(predictions_csv_path),
        "buy_charts_html": str(buy_charts_path),
    }


__all__ = ["REPORT_FIELDS", "write_daily_reports"]
