from __future__ import annotations

import re

import pytest

from a_share_scanner.current_report import render_current


def _chart() -> dict:
    return {
        "legs": [
            {"idx": 8, "t1": "2026-12-11 13:00:00", "t2": "2026-12-11 13:30:00",
             "p1": 10.0, "p2": 10.8, "low": 9.9, "high": 10.9, "is_sure": True},
            {"idx": 9, "t1": "2026-12-11 13:30:00", "t2": "2026-12-11 15:00:00",
             "p1": 10.8, "p2": 10.2, "low": 10.1, "high": 10.8, "is_sure": False},
        ],
        "centers": [{"start_seg_idx": 8, "end_seg_idx": 9, "zd": 10.2, "zg": 10.6}],
        "strokes": [
            {"idx": 20, "t1": "2026-12-11 14:30:00", "t2": "2026-12-11 14:45:00",
             "p1": 10.7, "p2": 10.15},
            {"idx": 21, "t1": "2026-12-11 14:45:00", "t2": "2026-12-11 15:00:00",
             "p1": 10.15, "p2": 10.25},
        ],
        "bars": [
            {"time": "2026-12-11 14:55:00", "open": 10.20, "high": 10.28, "low": 10.15, "close": 10.24},
            {"time": "2026-12-11 15:00:00", "open": 10.24, "high": 10.30, "low": 10.20, "close": 10.25},
        ],
    }


def _payload(recommendations: list[dict]) -> dict:
    return {
        "base_level": "5M", "target_level": "L0", "historical_bsp_scan": False,
        "expected_bar_time": "2026-12-11 15:00:00", "symbol_count": 3,
        "success_count": 2, "failure_count": 1, "earlier_bar_count": 0,
        "no_signal_count": 1, "recommendations": recommendations,
        "results": [{"symbol": "sh.600000", "name": "浦发<script>alert(1)</script>"}],
    }


def _item(**overrides) -> dict:
    item = {
        "symbol": "sh.600000", "side": "buy", "bsp_code": "1B", "target_level": "L0",
        "price": 10.20, "current_price": 10.25, "confirmation_time": "2026-12-11 15:00:00",
        "fractal_time": "2026-12-11 14:55:00", "chart": _chart(),
    }
    item.update(overrides)
    return item


def test_renders_same_current_buy_list_and_escapes_html(tmp_path):
    body, chart_path = render_current(
        payload=_payload([_item()]), run_dir=tmp_path, trade_date="2026-12-11",
    )
    page = chart_path.read_text(encoding="utf-8")
    selection_id = re.search(r"编号 ([0-9a-f]{16})", body).group(1)

    assert body == (tmp_path / "body.txt").read_text(encoding="utf-8")
    assert "sh.600000" in body and "1B" in body
    assert selection_id in page and "stock-1" in page and "l0-chart" in page and "inner-chart" in page
    assert "<script>alert(1)</script>" not in page
    assert "浦发&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script src=" not in page and "<link" not in page and "fetch(" not in page
    assert "卖" not in body and "卖" not in page


def test_empty_list_still_writes_matching_empty_booklet(tmp_path):
    payload = _payload([])
    payload["no_signal_count"] = 2
    body, chart_path = render_current(payload=payload, run_dir=tmp_path, trade_date="2026-12-11")
    page = chart_path.read_text(encoding="utf-8")

    assert "当日本轮没有符合条件的确认买点" in body
    assert "本日图册同步保留空名单" in body
    assert "可展开查看" not in body
    assert "当日本轮没有符合条件的确认买点" in page
    assert "本轮名单 0 只" in body and "LIST" in page


def test_long_body_keeps_every_recommendation_for_sender_segmentation(tmp_path):
    items = [_item(symbol=f"sh.{600000 + number:06d}") for number in range(80)]
    payload = _payload(items)
    payload.update(symbol_count=80, success_count=80, failure_count=0, no_signal_count=0)
    body, chart_path = render_current(payload=payload, run_dir=tmp_path, trade_date="2026-12-11")

    assert len(body) > 3500
    assert "1. sh.600000" in body and "80. sh.600079" in body
    assert chart_path.read_text(encoding="utf-8").count('class="stock-card"') == 80


@pytest.mark.parametrize("change", [
    {"side": "sell"}, {"bsp_code": "PZBC_B"}, {"target_level": "L1"},
    {"prediction": {"status": "near"}}, {"historical": True}, {"chart": None},
])
def test_rejects_non_current_or_non_formal_recommendations(tmp_path, change):
    with pytest.raises(ValueError):
        render_current(
            payload=_payload([_item(**change)]), run_dir=tmp_path, trade_date="2026-12-11",
        )
    assert not (tmp_path / "body.txt").exists()
    assert not (tmp_path / "daily_buy_charts.html").exists()
