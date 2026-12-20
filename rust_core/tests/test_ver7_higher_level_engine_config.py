from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "run_mt5_periodic_sync.py"
DEFAULT_CONFIG_PATH = ROOT / "config" / "mt5_sync.defaults.json"
LOCAL_CONFIG_PATH = ROOT / "config" / "mt5_sync.local.json"


def _load_periodic_module():
    script_dir = str(SCRIPT_PATH.parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    spec = importlib.util.spec_from_file_location("test_run_mt5_periodic_sync", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _base_config(tmp_path: Path, *, higher_level_engine: str) -> dict:
    return {
        "symbols": ["EURUSD"], "base_levels": ["1M"],
        "start_date": "2026-01-01", "end_date": "2026-01-02",
        "window_days": 40, "overlap_days": 5, "fetch_chunk_days": 14,
        "max_depth": 2, "max_workers": 1, "rest_between_cycles_seconds": 1,
        "rust_timeout_seconds": 30, "job_timeout_seconds": 30,
        "fetch_chunk_timeout_seconds": 30, "auxiliary_enabled": False,
        "output_dir": str(tmp_path / "artifacts" / "mt5_sync"),
        "mt5_files_dir": str(tmp_path / "mt5_files"),
        "validate_mt5_json_contracts": True,
        "center_recent_l2_count": 10,
        "mt5_display_enabled": True, "mt5_display_l0_recent_count": 500,
        "mt5_display_l1_recent_count": 0, "mt5_display_l2_recent_count": 0,
        "mt5_display_center_recent_count": 20,
        "higher_level_engine": higher_level_engine,
    }


def _run_main_once(module, monkeypatch, cfg: dict, *, failed: bool = False):
    output_dir = Path(cfg["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    Path(cfg["mt5_files_dir"]).mkdir(parents=True, exist_ok=True)
    captured: dict = {}

    monkeypatch.setattr(module, "load_config", lambda path: dict(cfg))

    def fake_cycle(**kwargs):
        captured.update(kwargs)
        if failed:
            return {
                "ok": 0, "failed": 1, "total_bars": 0,
                "failed_jobs": [{"symbol": "EURUSD", "base_level": "1M", "error": "sidepath failed"}],
                "results": [{"symbol": "EURUSD", "base_level": "1M", "status": "failed"}],
            }
        engine = kwargs["higher_level_engine"]
        row = {"symbol": "EURUSD", "base_level": "1M", "status": "ok", "L0": 10, "L1": 3, "L2": 1}
        row.update(
            higher_level_engine=engine,
            high_level_engine_status="published",
            authoritative_higher_level_engine="sidepath_same_level",
        )
        return {"ok": 1, "failed": 0, "total_bars": 100, "failed_jobs": [], "results": [row]}

    monkeypatch.setattr(module, "run_cycle", fake_cycle)
    def fake_signal_push(*, manifest, enabled, config_path):
        manifest["signal_push"] = {"enabled": enabled, "sent": False, "reason": "test"}
        captured["signal_push_enabled"] = enabled
        captured["signal_push_config_path"] = str(config_path)
        return manifest["signal_push"]
    monkeypatch.setattr(module, "apply_signal_push_to_cycle_manifest", fake_signal_push)
    monkeypatch.setattr(
        module,
        "validate_mt5_json_contracts",
        lambda mt5_dir, stubs, **kwargs: ([], {"complete_count": len(stubs), "stub_count": len(stubs)}),
    )
    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), "--run-once"])
    if failed and cfg["higher_level_engine"] == "sidepath":
        with pytest.raises(RuntimeError, match="legacy fallback is forbidden"):
            module.main()
    else:
        module.main()
    return json.loads((output_dir / "manifest.json").read_text(encoding="utf-8")), captured


def test_higher_level_engine_configs_default_to_authoritative_sidepath() -> None:
    paths = [
        DEFAULT_CONFIG_PATH,
        DEFAULT_CONFIG_PATH.with_name("mt5_sync.18.json"),
        DEFAULT_CONFIG_PATH.with_name("mt5_sync.v24_18.json"),
    ]
    if LOCAL_CONFIG_PATH.is_file():
        paths.append(LOCAL_CONFIG_PATH)
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["higher_level_engine"] == "sidepath"
        assert "sidepath_l0_to_l4_enabled" not in payload
        assert not {
            "mt5_display_bsp_recent_count",
            "bsp_recent_l2_case_count",
            "bsp_live_enabled",
            "bsp_flow_enabled",
            "ea_signal_enabled",
        }.intersection(payload)


def test_higher_level_engine_resolution_is_sidepath_only() -> None:
    module = _load_periodic_module()
    assert module._resolve_higher_level_engine(
        {},
        SimpleNamespace(higher_level_engine=None, enable_l0_l4_sidepath=False),
    ) == "sidepath"
    assert module._resolve_higher_level_engine(
        {"higher_level_engine": "sidepath"},
        SimpleNamespace(higher_level_engine=None, enable_l0_l4_sidepath=False),
    ) == "sidepath"
    for retired in ("legacy", "shadow"):
        with pytest.raises(ValueError, match="sidepath"):
            module._resolve_higher_level_engine(
                {"higher_level_engine": retired},
                SimpleNamespace(higher_level_engine=None, enable_l0_l4_sidepath=False),
            )
    with pytest.raises(ValueError, match="sidepath_l0_to_l4_enabled has been removed"):
        module._resolve_higher_level_engine(
            {"sidepath_l0_to_l4_enabled": True},
            SimpleNamespace(higher_level_engine=None, enable_l0_l4_sidepath=False),
        )


def test_periodic_runner_passes_engine_into_each_symbol_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_periodic_module()
    manifest, captured = _run_main_once(module, monkeypatch, _base_config(tmp_path, higher_level_engine="sidepath"))
    assert captured["higher_level_engine"] == "sidepath"
    assert manifest["higher_level_engine"] == "sidepath"
    assert manifest["authoritative_higher_level_engine"] == "sidepath_same_level"
    assert manifest["l0_to_l4_sidepath"]["execution"] == "inside_each_symbol_job"
    assert manifest["signal_push"]["enabled"] is False


def test_periodic_runner_can_enable_idempotent_signal_push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_periodic_module()
    cfg = _base_config(tmp_path, higher_level_engine="sidepath")
    cfg.update({"signal_push_enabled": True, "signal_push_config_path": "config/mt5_signal_push.json"})
    manifest, captured = _run_main_once(module, monkeypatch, cfg)
    assert manifest["signal_push"]["enabled"] is True
    assert captured["signal_push_enabled"] is True
    assert captured["signal_push_config_path"].endswith("config\\mt5_signal_push.json")


def test_sidepath_job_failure_is_strict_without_legacy_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_periodic_module()
    manifest, captured = _run_main_once(
        module,
        monkeypatch,
        _base_config(tmp_path, higher_level_engine="sidepath"),
        failed=True,
    )
    assert captured["higher_level_engine"] == "sidepath"
    assert manifest["l0_to_l4_sidepath"]["status"] == "error"
    assert manifest["l0_to_l4_sidepath"]["alert_required"] is True
