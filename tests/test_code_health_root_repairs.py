from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
for source in (ROOT / "delivery/src", ROOT / "rust_core/src"):
    sys.path.insert(0, str(source))


def test_workbench_default_tracks_actual_rule_and_rejects_stale_pin():
    from a_share_scanner import workbench
    config = workbench.load_workbench_config()
    assert config["rules_version"] == workbench.l0_whole_priority.RULE_VERSION
    assert config["expected_algorithm_revision"] == "current"
    with pytest.raises(ValueError, match="current_rule"):
        workbench._resolved_config({"rules_version": "ver9_legal_whole_priority_v24_furthest_complete_prefix_live_tail"})


@pytest.mark.parametrize("missing", [False, True])
def test_monitor_supplies_validated_official_layers_and_reports_shortage(monkeypatch, missing):
    from chan_recursive_engine import api, production_api
    from chan_recursive_engine.signals.realtime import engine
    raw = [{"idx": 1, "p1": 1, "p2": 2}]
    monkeypatch.setattr(api, "compute_level0_from_klines", lambda **kwargs: SimpleNamespace(
        data=SimpleNamespace(to_dict=lambda: {"segments": raw})))
    levels = {level: {"segments": [{"idx": 1, "p1": 1, "p2": i + 2}]}
              for i, level in enumerate(("L0", "L1", "L2"))}
    if missing:
        levels["L2"]["segments"] = []
    bundle = {"levels": levels, "centers_by_level": {"L1": [{"center_id": 1}]}}
    captured = []
    def snapshot(rows, **kwargs):
        assert rows == raw
        return bundle
    monkeypatch.setattr(production_api, "build_official_sidepath_snapshot", snapshot)
    monkeypatch.setattr(production_api, "validate_l0_to_l4_sidepath_bundle", lambda b: {"passed": b is bundle})
    def signals(**kwargs):
        captured.append(kwargs)
        return {"signals": [], "context_counts": {"L2": {"segments": 1}}}
    monkeypatch.setattr(engine, "run_realtime_signal_engine", signals)
    monitor = engine.RealTimeMonitor(["TEST"])
    assert monitor._run_signal_engine("TEST", []) == []
    if missing:
        assert captured == []
        assert monitor.analysis_status["TEST"] == {"status": "insufficient_structure", "missing_levels": ["L2"]}
    else:
        assert captured[0]["layers"]["L2"] == levels["L2"]["segments"]
        assert captured[0]["zs_by_level"]["L1"] == bundle["centers_by_level"]["L1"]
        assert monitor.analysis_status["TEST"]["status"] == "analyzed"


def test_monitor_rejects_invalid_structure_before_signal_execution(monkeypatch):
    from chan_recursive_engine import api, production_api
    from chan_recursive_engine.signals.realtime import engine
    monkeypatch.setattr(api, "compute_level0_from_klines", lambda **kwargs: SimpleNamespace(
        data=SimpleNamespace(to_dict=lambda: {"segments": []})))
    monkeypatch.setattr(production_api, "build_official_sidepath_snapshot", lambda *args, **kwargs: {})
    monkeypatch.setattr(production_api, "validate_l0_to_l4_sidepath_bundle", lambda b: {"passed": False, "errors": ["invalid"]})
    monkeypatch.setattr(engine, "run_realtime_signal_engine", lambda **kwargs: pytest.fail("invalid structure used"))
    monitor = engine.RealTimeMonitor(["TEST"])
    with pytest.raises(ValueError, match="contract_failed"):
        monitor._run_signal_engine("TEST", [])
    assert monitor.analysis_status["TEST"]["status"] == "invalid_structure"


def test_legacy_telegram_entry_forwards_original_arguments(monkeypatch):
    source = ROOT / "delivery/scripts/run_a_share_daily_recommendation_tg.py"
    spec = importlib.util.spec_from_file_location("legacy_tg_entry", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    forwarded = SimpleNamespace(main=lambda argv: calls.append(argv) or 7)
    loader = SimpleNamespace(exec_module=lambda target: setattr(target, "main", forwarded.main))
    monkeypatch.setattr(module.importlib.util, "spec_from_file_location", lambda name, path: SimpleNamespace(
        loader=loader, origin=str(path), submodule_search_locations=None, has_location=False))
    monkeypatch.setattr(module.importlib.util, "module_from_spec", lambda spec: SimpleNamespace())
    args = ["--no-send", "--config", "test.json", "--limit", "1"]
    assert module.main(args) == 7 and calls == [args]


def test_changed_mql_revision_reconciles_all_rows_before_acknowledging():
    source = (ROOT / "delivery/mql/DrawChanSidepathL0L4.mq5").read_text(encoding="utf-8-sig")
    body = source.split("bool DrawSegmentsFromJsonSlot(", 1)[1].split("bool ShouldRenderBspAction", 1)[0]
    assert "tailChars" not in body and "quickStartIndex" not in body
    assert "int created = 0;" in body
    assert body.index("bool reconcileDue") < body.index("probeRevision == knownRevision")
    assert "if(!reconcileDue && hasMeta && cachedFingerprint == renderFingerprint" in body
    assert body.index("if(created != expectedCount)") < body.index("WriteSlotMeta(")
    time_failure = body.split('if(dt1 == 0 || dt2 == 0)', 1)[1].split('double p1', 1)[0]
    assert "return false;" in time_failure and "continue;" not in time_failure
