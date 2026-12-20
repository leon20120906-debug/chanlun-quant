"""Current A-share diagnostics explain the live decision without changing it."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from a_share_scanner import current_l0 as stock
from a_share_scanner.position_ledger import load_position_ledger
from chan_bsp.live_generator import l0
from test_a_share_current_l0 import _setup


def test_trigger_and_consolidation_diagnostics_are_structured():
    triggered = l0.evaluate_l0_setup(**_setup("one"))
    assert triggered["diagnostic"]["reason_code"] == "TRIGGERED"
    assert triggered["diagnostic"]["candidate_code"] == "1B"
    assert triggered["diagnostic"]["evidence"]["strict_macd_divergence"] is True
    assert {row["code"] for row in triggered["diagnostic"]["checks"]} >= {
        "current_shape", "outer_divergence", "internal_divergence", "endpoint_trigger",
    }

    observed = l0.evaluate_l0_setup(**_setup("range"))
    assert observed["status"] == "CONSOLIDATION_WATCH"
    assert observed["diagnostic"]["reason_code"] == "CONSOLIDATION_WATCH"
    assert observed["diagnostic"]["candidate_code"] == "PZBC_B"
    assert "仅观察" in observed["diagnostic"]["reason_cn"]


def test_failed_internal_divergence_reports_exact_next_condition(monkeypatch):
    monkeypatch.setattr(l0, "_strict_inner_step", lambda *a, **k: {
        "status": "WARN", "title_cn": "内部笔力度仍强",
        "detail_cn": "柱面积缩小，但 DIF、DEA 均未减弱。",
        "evidence": {
            "price_extended": True, "prev_area": 0.641, "curr_area": 0.437,
            "area_shrink": True, "strict_macd_divergence": False,
        },
    })
    result = l0.evaluate_l0_setup(**_setup("three"))
    diagnostic = result["diagnostic"]
    assert result["recommendation"] is None
    assert diagnostic["reason_code"] == "INTERNAL_DIVERGENCE_WAIT"
    assert diagnostic["evidence"] == {
        "price_extended": True, "reference_area": 0.641, "current_area": 0.437,
        "area_shrink": True, "strict_macd_divergence": False,
    }
    assert "DIF、DEA" in diagnostic["next_cn"]


def test_unheld_sell_is_skipped_without_exposing_a_sell_setup(tmp_path, monkeypatch):
    now = datetime(2026, 12, 11, 15, 5)
    rows = [{"time": str(now - timedelta(minutes=5 * i))} for i in range(800, 0, -1)]
    monkeypatch.setattr(stock, "run_rust_l0", lambda *a, **kw: {
        "segments": [{"dir": "UP", "p1": 1, "p2": 2}], "bar_count": 800,
    })
    result = stock.analyze_current_l0(
        symbol="sh.600000", rows=rows, ledger=load_position_ledger(None),
        now=now, previous=None, work_dir=tmp_path,
    )
    diagnostic = result["diagnostic"]
    assert diagnostic["reason_code"] == "SELL_SCAN_SKIPPED_UNHELD"
    assert diagnostic["candidate_code"] is None
    assert diagnostic["evidence"] == {"terminal_direction": "up"}


def test_native_tail_not_ready_has_machine_readable_reason():
    result = stock._evaluate_native(
        symbol="sh.600000", rows=[], native_payload={"segments": [{}]}, anchors={},
    )
    assert result["diagnostic"]["reason_code"] == "L0_TAIL_NOT_READY"
    assert result["diagnostic"]["checks"][0]["state"] == "WAIT"
