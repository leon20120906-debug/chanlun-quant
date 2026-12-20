from pathlib import Path

import pytest

from a_share_scanner.current_watch import write_current_watch, write_second_watch
from a_share_scanner.current_scan import _public_value


def test_check_states_survive_public_filter_but_anchor_store_stays_private():
    source = {"state": {"anchors": {"1B": {}}}, "diagnostic": {
        "checks": [{"state": state} for state in ("PASS", "WAIT", "FAIL")]}}
    assert _public_value(source) == {"diagnostic": source["diagnostic"]}


def _diag(code, reason, next_step, candidate=None, checks=()):
    return {
        "schema_version": "a_share_current_l0_diagnostic_v1",
        "reason_code": code,
        "reason_cn": reason,
        "next_cn": next_step,
        "candidate_code": candidate,
        "checks": list(checks),
        "evidence": {"reference_area": 2.1, "current_area": 1.2},
    }


def test_watch_is_offline_searchable_paginated_and_separates_states(tmp_path):
    payload = {
        "generated_at": "2026-12-11 16:08:00",
        "expected_bar_time": "2026-12-11 15:00:00",
        "results": [
            {
                "symbol": "sh.600001", "name": "正式买点", "status": "TRIGGERED",
                "sell_enabled": False,
                "recommendation": {"side": "buy", "bsp_code": "3B", "target_level": "L0"},
                "diagnostic": _diag("TRIGGERED", "严格条件全部通过。", "保持观察失效线。", "3B",
                                    [{"code": "inner", "label_cn": "内部笔背驰", "state": "PASS",
                                      "detail_cn": "严格背驰成立。"}]),
            },
            {
                "symbol": "sz.000002", "name": "临近候选", "status": "NO_CURRENT_SIGNAL",
                "recommendation": None,
                "diagnostic": _diag("INTERNAL_DIVERGENCE_WAIT", "内部笔严格背驰尚未成立。",
                                    "等待 DIF、DEA 至少一条减弱。", "3B",
                                    [{"code": "shape", "label_cn": "当前形态", "state": "PASS",
                                      "detail_cn": "三买结构进入观察。"},
                                     {"code": "inner", "label_cn": "内部笔背驰", "state": "WAIT",
                                      "detail_cn": "柱面积已缩小，黄白线尚未减弱。"}]),
            },
            {
                "symbol": "sh.600003", "name": "盘背<script>alert(1)</script>",
                "status": "CONSOLIDATION_WATCH", "recommendation": None,
                "diagnostic": _diag("CONSOLIDATION_WATCH", "单中枢盘背成立。", "只观察反向结构。", "PZBC_B",
                                    [{"code": "outer", "label_cn": "盘背", "state": "PASS",
                                      "detail_cn": "面积缩小。"}]),
            },
            {
                "symbol": "sh.600004", "name": "无持仓卖点", "status": "NO_CURRENT_SIGNAL",
                "sell_enabled": False, "recommendation": None,
                "diagnostic": _diag("INTERNAL_DIVERGENCE_WAIT", "卖点候选。", "等待。", "1S"),
            },
            {"symbol": "sz.000005", "name": "失败股", "status": "FAILED", "error_type": "ValueError",
             "error": "bad <input>", "recommendation": None},
            {"symbol": "sz.000006", "name": "过期股", "status": "EARLIER_BAR", "recommendation": None},
            {"symbol": "sz.000007", "name": "持仓变化", "status": "HOLDING_CHANGED", "recommendation": None},
        ],
    }

    path = write_current_watch(payload, tmp_path)
    assert path == tmp_path / "watch.html"
    text = path.read_text(encoding="utf-8")
    assert "charset=\"utf-8\"" in text.lower()
    assert "Times New Roman" in text and "KaiTi" in text
    assert "每页 50 只" in text and "filterRows" in text
    assert "正式确认" in text and "观察中，未确认" in text
    assert "PZBC_B · 仅观察" in text
    assert "失败 1" in text and "时点过早 1" in text and "持仓变化 1" in text
    assert "内部笔严格背驰尚未成立" in text
    assert text.index("临近候选") < text.index("过期股")
    assert "盘背&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "bad &lt;input&gt;" in text
    assert "<script>alert(1)</script>" not in text
    assert "1S" not in text and "卖点候选" not in text
    assert "https://" not in text and "http://" not in text


def test_watch_rejects_non_result_payload(tmp_path):
    with pytest.raises(ValueError, match="results"):
        write_current_watch({"results": {}}, tmp_path)


def test_watch_renders_large_list_without_external_files(tmp_path):
    rows = [{
        "symbol": f"sh.{i:06d}", "name": f"样本{i}", "status": "NO_CURRENT_SIGNAL",
        "recommendation": None,
        "diagnostic": _diag("NO_CURRENT_SETUP", "结构尚未形成。", "等待走势完成。"),
    } for i in range(5000)]
    path = write_current_watch({"expected_bar_time": "2026-12-11 15:00:00", "results": rows}, tmp_path)
    assert path.stat().st_size < 8_000_000
    assert path.read_text(encoding="utf-8").count('class="stock-card') == 5000


def test_first_buy_watch_tiers_sort_filter_explain_and_reject_ineligible_rows(tmp_path):
    def observed(symbol, tier, **changes):
        row = {
            "symbol": symbol, "name": f"观察{tier}", "status": "NO_CURRENT_SIGNAL",
            "recommendation": None,
            "diagnostic": _diag("NO_CURRENT_SETUP", "普通诊断。", "等待。", "1B"),
            "first_buy_watch": {
                "tier": tier,
                "reason_cn": f"<第{tier}档>当前原因",
                "next_cn": f"第{tier}档下一步",
                "evidence": {
                    "dd": 9.1 + tier, "tail_low": 9.5 + tier,
                    "prior_low": 8.8 + tier, "rebound_high": 10.5 + tier,
                    "center_floor": 9.0 + tier, "reference_area": 2.2,
                    "current_area": 1.3, "pen_reference_area": 0.9,
                    "pen_current_area": 0.4,
                },
            },
        }
        row.update(changes)
        return row

    results = [
        observed("sh.600003", 3),
        {"symbol": "sh.600000", "name": "正式点", "status": "TRIGGERED",
         "sell_enabled": False,
         "recommendation": {"side": "buy", "bsp_code": "1B", "target_level": "L0"},
         "diagnostic": _diag("TRIGGERED", "正式。", "监控。", "1B")},
        observed("sh.600002", 2),
        observed("sh.600001", 1),
        {"symbol": "sh.600009", "name": "普通", "status": "NO_CURRENT_SIGNAL",
         "recommendation": None, "diagnostic": _diag("NO_CURRENT_SETUP", "普通。", "等待。")},
        observed("sh.600004", 1, status="EARLIER_BAR"),
        observed("sh.600005", 1, status="FAILED", error="sample"),
        observed("sh.600006", 1, diagnostic=_diag(
            "STRUCTURE_INVALIDATED", "失效。", "等待新结构。", "1B")),
        observed("sh.600007", 1, status="HOLDING_CHANGED"),
        observed("sh.600008", 1, diagnostic=_diag(
            "INTERNAL_DIVERGENCE_WAIT", "卖点。", "等待。", "1S")),
        observed("sh.600010", 1, status="TRIGGERED"),
    ]
    path = write_current_watch({
        "generated_at": "2026-12-11 16:08:00",
        "expected_bar_time": "2026-12-11 15:00:00",
        "results": results,
    }, tmp_path)
    text = path.read_text(encoding="utf-8")

    assert "一级观察 1" in text and "二级观察 1" in text and "结构复核 1" in text
    assert '<option value="tiers">只看一买三档 3</option>' in text
    assert '<option value="1">一级观察 1</option>' in text
    assert '<option value="2">二级观察 1</option>' in text
    assert '<option value="3">结构复核 1</option>' in text
    assert 'data-watch-tier="1"' in text and 'data-watch-tier="2"' in text
    assert 'data-watch-tier="3"' in text
    assert "三档只观察，不代表正式买点" in text
    assert "&lt;第1档&gt;当前原因" in text and "<第1档>" not in text
    for label in ("后中枢成员低点", "末段低点", "前低", "反弹高点", "中枢下沿",
                  "参照走势面积", "当前走势面积", "参照笔面积", "当前笔面积"):
        assert label in text
    assert text.index("正式点") < text.index("观察1") < text.index("观察2") < text.index("观察3")
    for symbol in ("sh.600004", "sh.600005", "sh.600006", "sh.600007",
                   "sh.600008", "sh.600010"):
        marker = text[text.index(symbol): text.index(symbol) + 500]
        assert "一买观察" not in marker
    assert "watchTier" in text and "dataset.watchTier" in text


def _track(code, stage, *, active=True, suffix=""):
    return {
        "code": code,
        "stage": stage,
        "stage_cn": f"<{stage}>阶段{suffix}",
        "detail_cn": f"当前详情{suffix}",
        "next_cn": f"下一步{suffix}",
        "active": active,
        "first_time": "2026-12-11 10:05:00",
        "first_price": 10.25,
    }


def test_second_tracks_sort_filter_and_preserve_sell_holding_gate(tmp_path):
    rows = [
        {
            "symbol": "sh.600000", "name": "普通三档", "status": "NO_CURRENT_SIGNAL",
            "recommendation": None, "diagnostic": _diag("NO_CURRENT_SETUP", "普通。", "等待。", "1B"),
            "first_buy_watch": {"tier": 1, "reason_cn": "一级。", "next_cn": "再检查。"},
        },
        {
            "symbol": "sh.600001", "name": "二买跟踪", "status": "NO_CURRENT_SIGNAL",
            "recommendation": None, "diagnostic": _diag("NO_CURRENT_SETUP", "普通。", "等待。"),
            "second_tracks": [_track("2B", "FIRST_RETURN", suffix="<script>alert(1)</script>")],
        },
        {
            "symbol": "sh.600002", "name": "持仓二卖", "status": "NO_CURRENT_SIGNAL",
            "sell_enabled": True, "recommendation": None,
            "diagnostic": _diag("NO_CURRENT_SETUP", "普通。", "等待。"),
            "second_tracks": [_track("2S", "DEPARTURE")],
        },
        {
            "symbol": "sh.600003", "name": "无仓二卖", "status": "NO_CURRENT_SIGNAL",
            "sell_enabled": False, "recommendation": None,
            "diagnostic": _diag("SELL_SCAN_SKIPPED_UNHELD", "未持仓。", "等待。"),
            "second_tracks": [_track("2S", "FIRST_RETURN")],
        },
        {
            "symbol": "sh.600004", "name": "旧二买失效", "status": "NO_CURRENT_SIGNAL",
            "recommendation": None, "diagnostic": _diag("NO_CURRENT_SETUP", "普通。", "等待。"),
            "second_tracks": [_track("2B", "INVALIDATED", active=False)],
        },
        {
            "symbol": "sh.600005", "name": "旧二买完成", "status": "NO_CURRENT_SIGNAL",
            "recommendation": None, "diagnostic": _diag("NO_CURRENT_SETUP", "普通。", "等待。"),
            "second_tracks": [_track("2B", "COMPLETED", active=False)],
        },
        {
            "symbol": "sh.600006", "name": "过期跟踪", "status": "EARLIER_BAR",
            "recommendation": None, "second_tracks": [_track("2B", "FIRST_RETURN")],
        },
        {
            "symbol": "sh.600007", "name": "持仓已变", "status": "HOLDING_CHANGED",
            "sell_enabled": True, "recommendation": None,
            "second_tracks": [_track("2S", "FIRST_RETURN")],
        },
        {
            "symbol": "sh.600008", "name": "正式点", "status": "TRIGGERED",
            "recommendation": {"side": "buy", "bsp_code": "2B", "target_level": "L0"},
            "diagnostic": _diag("TRIGGERED", "正式。", "监控。", "2B"),
            "second_tracks": [_track("2B", "CONFIRMED", active=False)],
        },
    ]
    path = write_current_watch({
        "expected_bar_time": "2026-12-11 15:00:00",
        "generated_at": "2026-12-11 16:05:00",
        "results": rows,
    }, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "二买跟踪 1" in text and "持仓二卖跟踪 1" in text
    assert '<option value="2B">二买跟踪 1</option>' in text
    assert '<option value="2S">持仓二卖跟踪 1</option>' in text
    assert 'data-second-track="2B"' in text and 'data-second-track="2S"' in text
    assert text.index("sh.600008") < text.index("sh.600001") < text.index("sh.600000")
    assert "&lt;FIRST_RETURN&gt;阶段&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "<script>alert(1)</script>" not in text
    assert "一类点 10.25" in text and "2026-12-11 10:05:00" in text
    assert "无仓二卖" in text and "持仓二卖" in text
    for name in ("无仓二卖", "过期跟踪", "持仓已变"):
        marker = text[text.index(name): text.index(name) + 800]
        assert "二类持续跟踪" not in marker
    for name in ("旧二买失效", "旧二买完成"):
        marker = text[text.index(name): text.index(name) + 900]
        assert "已退出" in marker and "正在跟踪" not in marker
    assert "secondTrack" in text and "dataset.secondTrack" in text


def test_second_watch_is_current_only_and_handles_empty_payload(tmp_path):
    rows = [
        {
            "symbol": "sh.600001", "name": "二买", "status": "NO_CURRENT_SIGNAL",
            "recommendation": None, "second_tracks": [_track("2B", "DEPARTURE")],
        },
        {
            "symbol": "sh.600002", "name": "二卖", "status": "NO_CURRENT_SIGNAL",
            "sell_enabled": True, "recommendation": None,
            "second_tracks": [_track("2S", "FIRST_RETURN")],
        },
        {
            "symbol": "sh.600003", "name": "隐藏卖点", "status": "NO_CURRENT_SIGNAL",
            "sell_enabled": False, "recommendation": None,
            "second_tracks": [_track("2S", "FIRST_RETURN")],
        },
        {
            "symbol": "sh.600004", "name": "三买候选", "status": "CURRENT_SUBLEVEL_CANDIDATE",
            "sell_enabled": False, "recommendation": None, "second_tracks": [],
            "current_sublevel_candidate": {
                "bsp_code": "3B", "side": "buy", "target_level": "L0",
                "price": 12.3, "invalidation_price": 11.8,
                "observed_at": "2026-12-11 14:55:00", "fractal_time": "2026-12-11 14:55:00",
                "formal_bsp": False, "revocable": True,
            },
        },
    ]
    payload = {
        "expected_bar_time": "2026-12-11 14:55:00",
        "generated_at": "2026-12-11 14:56:00",
        "unavailable_count": 3,
        "results": rows,
    }
    path = write_second_watch(payload, tmp_path)
    assert path == tmp_path / "second_watch.html"
    text = path.read_text(encoding="utf-8")
    assert "二类买卖点持续跟踪" in text and "14:55:00" in text
    assert "数据暂缺 3" in text and "当下提示，可撤销" in text
    assert "二买" in text and "二卖" in text and "三买候选" in text and "隐藏卖点" not in text
    assert "当下提示，可撤销" in text and "失效价" in text
    assert "A股 5分钟当下 L0 观察清单" not in text
    assert "https://" not in text and "http://" not in text

    empty = write_second_watch({
        "expected_bar_time": "2026-12-11 15:00:00", "results": [], "unavailable_count": 5,
    }, tmp_path / "empty")
    empty_text = empty.read_text(encoding="utf-8")
    assert "当前没有二、三类买卖点跟踪或下级候选" in empty_text
    assert "数据暂缺 5" in empty_text
