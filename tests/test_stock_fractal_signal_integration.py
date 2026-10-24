"""Public signal/ledger/export wiring; structural proof is tested separately."""
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()
from a_share_scanner import l0_signals, l0_signal_state, scanner, report


def _fixture(side="buy", count=5):
    stamp = datetime(2026, 10, 9, 9, 35)
    rows = [{"time": (stamp + timedelta(minutes=5*i)).strftime("%Y-%m-%d %H:%M:%S"),
             "closed_at": (stamp + timedelta(minutes=5*i)).strftime("%Y-%m-%d %H:%M:%S"),
             "open": 100, "high": 101, "low": 99, "close": 100, "volume": 100}
            for i in range(count)]
    atom = {"idx": 1, "t1": rows[0]["time"], "t2": rows[2]["time"],
            "p1": 110, "p2": 90, "low": 90, "high": 110, "direction": "down",
            "is_sure": False, "source_root_l0_segment_indices": [1]}
    bundle = {"levels": {"L0": {"segments": [atom]}}, "centers_by_level": {"L0": []},
              "analysis_report": {"levels": [{"level": "L0", "payload": {
                  "segments": [atom], "final_units": []}}]}}
    raw = {"event_id": "fractal-"+side, "symbol": "sh.600000", "target_level": "L0", "base_level": "5M",
           "side": side, "bsp_code": "1B" if side == "buy" else "1S", "bsp_family": "first",
           "event_time": rows[2]["time"], "event_price": 90 if side == "buy" else 110,
           "signal_kind": "divergence_fractal", "signal_evidence": {
               "verified": True, "evidence_revision": "fixed-three-stage-proof"},
           "invalidation": {"price": 90 if side == "buy" else 110, "operator": "<" if side == "buy" else ">"}}
    return bundle, rows, raw


def _patch_producer(monkeypatch, raw):
    # Only isolate producer proof here: the worker tests real structural gates.
    guard = lambda event: event.get("signal_kind") == "divergence_fractal" and (event.get("signal_evidence") or {}).get("verified") is True
    monkeypatch.setattr(l0_signals, "derive_fractal_bsp_events", lambda **kwargs: {"events": [deepcopy(raw)], "diagnostics": {}}, raising=False)
    monkeypatch.setattr(l0_signals, "fractal_signal_verified", guard, raising=False)
    from a_share_scanner import fractal_bsp
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", guard)
    original = getattr(l0_signal_state, "_signal_verified", None)
    monkeypatch.setattr(l0_signal_state, "_signal_verified", lambda e: guard(e) or (original(e) if original else False), raising=False)


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_fractal_trigger_is_public_signal_before_native_completion(monkeypatch, side):
    bundle, rows, raw = _fixture(side)
    _patch_producer(monkeypatch, raw)
    payload = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440, observed_at="actual-now")
    event = next(e for e in payload["events"] if e["event_id"] == raw["event_id"])
    assert event["state"] == "SIGNAL_CONFIRMED"
    assert event["candidate_bucket"] == "confirmed"
    assert event["confirmation_time"] == rows[-1]["closed_at"]
    assert event["signal_price"] == rows[-1]["close"]
    assert event["formal_completion"] is False
    assert event["freshness"]["confirmation_expire_minutes"] == 1440
    assert event["is_prospective"] is False
    assert event in payload["recommendations"]


def test_fractal_ledger_retains_first_trigger_then_withdraws(monkeypatch):
    bundle, rows, raw = _fixture()
    _patch_producer(monkeypatch, raw)
    first = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440, observed_at="first-now")
    first_event = next(e for e in first["events"] if e["event_id"] == raw["event_id"])
    raw["signal_evidence"]["evidence_revision"] = "same-active-endpoint-current-proof-updated"
    rows.append({**rows[-1], "time": "2026-10-09 10:00:00", "closed_at": "2026-10-09 10:00:00", "close": 102})
    second = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440, observed_at="second-now", previous_signal_state=first["signal_state_proposal"])
    event = next(e for e in second["events"] if e["event_id"] == raw["event_id"])
    assert event["confirmation_time"] == first_event["confirmation_time"]
    assert event["signal_price"] == first_event["signal_price"]
    monkeypatch.setattr(l0_signals, "derive_fractal_bsp_events", lambda **kwargs: {"events": [], "diagnostics": {}})
    third = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440, observed_at="third-now", previous_signal_state=second["signal_state_proposal"])
    assert third["signal_state_proposal"]["records"][raw["event_id"]]["state"] == "WITHDRAWN"
    assert not third["recommendations"]


@pytest.mark.parametrize("age,expected", [(48,"eligible"),(49,"aged_out")])
def test_fractal_signal_keeps_48_bar_price_age(monkeypatch, age, expected):
    bundle, rows, raw = _fixture(count=age+3)
    _patch_producer(monkeypatch, raw)
    result = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440)
    event = next(e for e in result["events"] if e["event_id"] == raw["event_id"])
    assert event["recommendation_status"] == expected
    assert event["freshness"]["event_age_bars"] == age


def test_fractal_signal_replay_is_a_signal_without_live_recommendation(monkeypatch):
    bundle, rows, raw = _fixture()
    _patch_producer(monkeypatch, raw)
    result = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440, replay=True)
    event = next(e for e in result["events"] if e["event_id"] == raw["event_id"])
    assert event["state"] == "SIGNAL_CONFIRMED"
    assert event["recommendation_status"] == "replay_only"
    assert not result["recommendations"]


def test_prior_signal_keeps_its_identity_and_invalidation_when_new_low_forms(monkeypatch):
    bundle, rows, raw = _fixture()
    _patch_producer(monkeypatch, raw)
    first = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440)
    old_id = raw["event_id"]
    rows.extend([
        {**rows[-1], "time":"2026-10-09 10:00:00", "closed_at":"2026-10-09 10:00:00", "low":88},
        {**rows[-1], "time":"2026-10-09 10:05:00", "closed_at":"2026-10-09 10:05:00", "low":89},
    ])
    raw.update(event_id="new-lower-fractal", event_time=rows[-2]["time"], event_price=88,
               invalidation={"price":88,"operator":"<"})
    second = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440,
        previous_signal_state=first["signal_state_proposal"])
    records = second["signal_state_proposal"]["records"]
    assert records[old_id]["event_price"] == 90
    assert records[old_id]["state"] == "INVALIDATED"
    assert records[old_id]["withdrawn_at_market_time"] == rows[-2]["closed_at"]
    assert records[raw["event_id"]]["state"] == "ACTIVE"


@pytest.mark.parametrize("side,price", [("buy",89),("sell",111)])
def test_fractal_signal_keeps_price_invalidation(monkeypatch, side, price):
    bundle, rows, raw = _fixture(side)
    rows[-1]["low" if side == "buy" else "high"] = price
    _patch_producer(monkeypatch, raw)
    result = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440)
    event = next(e for e in result["events"] if e["event_id"] == raw["event_id"])
    assert event["recommendation_status"] == "invalidated"
    assert not result["recommendations"]


def test_fractal_buy_and_sell_export_as_actual_points(monkeypatch, tmp_path):
    projected = []
    for side in ("buy", "sell"):
        bundle, rows, raw = _fixture(side)
        _patch_producer(monkeypatch, raw)
        payload = l0_signals.build_l0_signal_bundle(bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440)
        projected.extend(scanner.l0_recommendation_candidates(payload, symbol="sh.600000", name="真实输出契约样本"))
    buy, sell = projected
    assert buy["candidate_bucket"] == sell["candidate_bucket"] == "confirmed"
    assert buy["signal_time"] and sell["signal_time"]
    assert buy["formal_completion"] is sell["formal_completion"] is False
    assert buy["signal_evidence"]["verified"] and sell["signal_evidence"]["verified"]
    paths = report.write_daily_reports(scan={"recommendation_level":"L0", "include_bsp_codes":["1B","3B"],
        "candidates":[buy], "sell_signals":[sell], "results":[]}, output_dir=tmp_path, trade_date="2026-10-09")
    main = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    sells = json.loads(Path(paths["sell_json"]).read_text(encoding="utf-8"))
    assert [e["side"] for e in main["candidates"]] == ["buy"]
    assert [e["bsp_code"] for e in sells["signals"]] == ["1S"]
    html = Path(paths["html"]).read_text(encoding="utf-8")
    assert 'data-signal-side="sell"' in html and "首次发出" in html and "信号价格" in html
    assert "signal_time" in Path(paths["sell_csv"]).read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("code", ["1B", "1S", "2B", "2S", "3B", "3S"])
def test_legacy_structure_cannot_bypass_formal_fractal_proof(code):
    legacy = {"event_id": "legacy-" + code, "bsp_code": code,
              "recommendation_status": "eligible", "formal_bsp": False}
    assert scanner.l0_recommendation_candidates(
        {"recommendations": [legacy]}, symbol="sh.600000", name="fixture"
    ) == []


def test_authority_third_structure_stays_diagnostic_without_terminal_proof(monkeypatch):
    bundle, rows, raw = _fixture()
    bundle["levels"]["L0"]["segments"][0]["is_sure"] = True
    raw.update(event_id="legacy-authority-third", bsp_code="3B", bsp_family="third",
               event_price=100, invalidation={"price": 90, "operator": "<"},
               source_root_l0_segment_indices=[1], as_of={"verified": True},
               stock_v40_event_evidence={"verified": True})
    raw.pop("signal_kind")
    raw.pop("signal_evidence")
    monkeypatch.setattr(l0_signals, "derive_fractal_bsp_events", lambda **kw: {"events": [], "diagnostics": {}})
    monkeypatch.setattr(l0_signals.first_class, "detect_first_class_events", lambda **kw: [])
    monkeypatch.setattr(l0_signals.second_class, "detect_second_class_events", lambda **kw: [])
    monkeypatch.setattr(l0_signals.third_class, "detect_third_class_events", lambda **kw: [])
    monkeypatch.setattr(l0_signals.l0_event_evidence, "derive_v40_stock_events", lambda **kw: [deepcopy(raw)])
    result = l0_signals.build_l0_signal_bundle(
        bundle=bundle, klines=rows, symbol="sh.600000", base_level="5M", expire_minutes=1440)
    event = next(e for e in result["events"] if e["event_id"] == raw["event_id"])
    assert event["recommendation_status"] == "historical_only"
    assert event["legacy_screening_status"] == "eligible"
    assert not event["freshness"]["fresh"]
    assert not result["recommendations"] and not result["signals"]
