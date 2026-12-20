from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner import workbench as wb
from a_share_scanner.workbench_online import observe_live
from chan_recursive_engine.a_share.kline_cache import write_cached_klines


def _rows(count=3):
    return [{"time": f"2026-09-24 09:{35 + 5 * i}:00", "closed_at": f"2026-09-24 09:{35 + 5 * i}:00",
             "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 100.0} for i in range(count)]


def _config(tmp_path):
    calendar = tmp_path / "calendar.json"
    calendar.write_text(json.dumps({"days": {"2026-09-24": "OPEN"}}), encoding="utf-8")
    return {"rules_version": wb.l0_whole_priority.RULE_VERSION, "cache_root": str(tmp_path / "cache"),
            "output_root": str(tmp_path / "output"), "state_root": str(tmp_path / "state"),
            "calendar_path": str(calendar), "rust_bin": str(tmp_path / "test.exe"),
            "min_kline_count": 1, "lookback_days": 183, "refresh": False}


def test_snapshot_current_closed_offline_reuse_and_failure(tmp_path, monkeypatch):
    config = _config(tmp_path)
    write_cached_klines(Path(config["cache_root"]), "sh.600000", _rows(), base_level="5M")
    calls = []

    def analyze(**kwargs):
        assert os.environ["CHAN_L0_RULESET"] == "ver9"
        assert os.environ["CHAN_L0_ENDPOINT_POLICY"] == "legacy_compatible"
        calls.append(kwargs)
        return {"structure_bundle": {"levels": {}}, "event_bundle": {"events": [], "prospective_tail_setups": []},
                "contract_validation": {"passed": True}, "level_counts": {}, "coverage": {}}

    monkeypatch.setattr(wb, "analyze_official_snapshot", analyze)
    import a_share_scanner.scanner as scanner
    monkeypatch.setattr(scanner, "fetch_symbol_klines", lambda **kwargs: pytest.fail("offline network access"))
    import a_share_scanner.workbench_report as report
    monkeypatch.setattr(report, "render_stock_report", lambda value: str(value["ok"]))
    path = Path(config["output_root"]) / "stocks/sh_600000/latest.json"
    for attempt in range(2):
        # A historical cutoff must remain offline even if a caller requests
        # refresh, otherwise saving that range truncates the shared cache.
        scan = wb.run_workbench_scan(["600000"], config, refresh=True, as_of="2026-09-24 09:42:00")
        assert scan["success_count"] == 1
        if attempt == 0:
            cached = json.loads(path.read_text(encoding="utf-8"))
            cached["live_bsp_snapshot"] = {"rules_revision": "old", "stage": "TRIGGERED"}
            path.write_text(json.dumps(cached), encoding="utf-8")
    assert len(calls) == 1
    assert len(calls[0]["klines"]) == 2
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    from chan_bsp.live_generator import RULES_REVISION
    assert snapshot["live_bsp_snapshot"]["rules_revision"] == RULES_REVISION
    assert snapshot["rule_version"] == wb.l0_whole_priority.RULE_VERSION
    assert snapshot["data_source"]["mode"] == "offline_cache"
    assert snapshot["online"]["confirmed"] == []
    monkeypatch.setattr(wb, "sidepath_algorithm_revision", lambda: "sha256:changed-source")
    changed = wb.run_workbench_scan(["600000"], config, as_of="2026-09-24 09:42:00")
    assert changed["success_count"] == 1 and len(calls) == 2
    assert changed["results"][0]["reused_analysis"] is False
    with pytest.raises(ValueError, match="fingerprint_mismatch"):
        wb.run_workbench_scan(["600000"], {**config, "expected_algorithm_revision": "sha256:old"})
    failed = wb.run_workbench_scan(["600000"], {**config, "min_kline_count": 9}, as_of="2026-09-24 09:42:00")
    assert failed["failure_count"] == 1
    assert json.loads(path.read_text(encoding="utf-8"))["ok"] is False
    with pytest.raises(ValueError, match="current_rule"):
        wb.run_workbench_scan(["600000"], {**config, "rules_version": "ver8"})


def test_live_end_clock_warmup_duplicate_revision_and_gap(tmp_path):
    config = _config(tmp_path)
    bundle = {"schema_version": "chan_bsp_events_v1", "status": "ok", "official_engine": "sidepath_same_level",
              "input_validation": {"passed": True}, "symbol": "sh.600000", "base_level": "5M",
              "snapshot_revision": "test-snapshot", "as_of_root_l0_idx": 1, "events": [], "prospective_tail_setups": []}

    def observe(rows, **kwargs):
        return observe_live(symbol="sh.600000", rows=rows, event_bundle=bundle, config=config,
                            algorithm_revision="v24-test", now=datetime(2026, 9, 24, 10), fresh=True, **kwargs)

    first = observe(_rows(1))
    assert first["status"] == "warmup" and first["confirmed"] == []
    assert first["clock"]["as_of_bar_close_time"] == "2026-09-24 09:35:00"
    assert observe(_rows(1))["status"] == "unchanged"
    second = observe(_rows(2))
    assert second["status"] == "observing" and second["clock"]["generation_seq"] == 2
    revised = _rows(2)
    revised[0]["close"] = 10.6
    assert observe(revised)["reason"] == "input_history_revised"
    gap = revised + [{**_rows(3)[-1], "time": "2026-09-24 09:50:00", "closed_at": "2026-09-24 09:50:00"}]
    recovery = observe(gap)
    assert recovery["status"] == "warmup" and recovery["confirmed"] == []
    assert recovery["reason"] == "closed_prefix_gap"


def test_market_structure_uses_explicit_end_stamp_and_keeps_mt5_open_semantics():
    from chan_bsp.market_structure_snapshot import _latest_closed_bar
    from chan_bsp.macd_input import KlinePrefixView
    row = {**_rows(1)[0], "bar_time_semantics": "end"}
    current, error = _latest_closed_bar(KlinePrefixView([row]), base_level="5M")
    assert not error
    assert current["bar_open_time"] == "2026-09-24 09:30:00"
    assert current["bar_close_time"] == "2026-09-24 09:35:00"
    mt5, error = _latest_closed_bar(_rows(1), base_level="5M")
    assert not error and mt5["bar_close_time"] == "2026-09-24 09:40:00"
    invalid, error = _latest_closed_bar([{**row, "closed_at": "2026-09-24 09:40:00"}], base_level="5M")
    assert invalid is None and "closed_at differs" in error


def test_stock_barrier_durably_retires_prior_first_class_anchor(tmp_path):
    from a_share_scanner.workbench_online import _active_anchors, _paths, block_live
    from chan_bsp.online import OnlineBspOrchestrator
    config = _config(tmp_path)
    state_path, _ = _paths("sh.600000", config)
    block_live("sh.600000", config, "initial_setup")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["realtime_first_class_anchor_ledger"] = [{
        "schema_version": "realtime_first_class_anchor_v1", "event_id": "old-first-buy",
        "state": "ACTIVE", "status": "ACTIVE", "is_backfilled": False}]
    state_path.write_text(json.dumps(state), encoding="utf-8")
    block_live("sh.600000", config, "closed_prefix_gap")
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    old = persisted["realtime_first_class_anchor_ledger"][0]
    assert old["state"] == old["status"] == "SUPERSEDED"
    assert old["supersede_reason"] == "closed_prefix_gap"
    restarted = OnlineBspOrchestrator(symbol="sh.600000", base_level="5M", state_path=state_path)
    assert _active_anchors(restarted.snapshot()["realtime_first_class_anchor_ledger"]) == []
    assert restarted.snapshot()["pending_blocked_gap_recovery"] is True
