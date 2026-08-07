from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share import run_daily_supervised as supervisor  # noqa: E402
from a_share.repair_kline_cache import (  # noqa: E402
    RepairError,
    _source_paths,
    apply_repair,
    build_repair_plan,
    classify_repair_target,
    dry_run_repair,
    rollback_repair,
)
from a_share_scanner.scanner import (  # noqa: E402
    OfficialAnalysisError,
    build_official_failure_diagnostics,
)
from chan_recursive_engine.a_share.cache_health import inspect_cache_health  # noqa: E402
from chan_recursive_engine.a_share.kline_cache import write_cached_klines  # noqa: E402
from chan_recursive_engine.io import data_sources  # noqa: E402


def _cn_bar(*, volume: object = 100.0, close: float = 10.1) -> dict[str, object]:
    return {
        "datetime": "2026-07-30 15:00",
        "open": 10.0,
        "high": 10.2,
        "low": 9.9,
        "close": close,
        "vol": volume,
    }


class _Params:
    KLINE_TYPE_1MIN = 8
    KLINE_TYPE_5MIN = 0
    KLINE_TYPE_15MIN = 1
    KLINE_TYPE_30MIN = 2
    KLINE_TYPE_1HOUR = 3
    KLINE_TYPE_DAILY = 9


class _CnApi:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def get_security_bars(self, **kwargs):
        return list(self.rows)

    def get_index_bars(self, **kwargs):
        return list(self.rows)

    def disconnect(self):
        pass


def _patch_cn(monkeypatch, rows: list[dict[str, object]]) -> None:
    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (object, _Params, [("fixture", "127.0.0.1", 7709)]),
    )
    monkeypatch.setattr(
        data_sources,
        "_connect_tdx_hq",
        lambda max_retry, **kwargs: _CnApi(rows),
    )


def test_pytdx_cn_exact_zero_sentinel_is_normalized_and_summarized(monkeypatch) -> None:
    data_sources.reset_tdx_cn_provider_summary()
    _patch_cn(monkeypatch, [_cn_bar(volume=data_sources.TDX_CN_ZERO_SENTINEL)])
    rows = data_sources.fetch_tdx_klines(
        symbol="sh.600000",
        base_level="5M",
        start_dt=datetime(2026, 7, 1),
        end_dt_exclusive=datetime(2026, 8, 1),
        market="cn",
        instrument="stock",
        max_retry=1,
        max_bars=800,
    )
    assert rows[0]["volume"] == 0.0
    summary = data_sources.tdx_cn_provider_summary("sh.600000")
    assert summary["zero_sentinel_count"] == 1
    assert summary["rejected_count"] == 0


@pytest.mark.parametrize("bad", [None, "garbage", float("nan"), float("inf"), -1.0, 1e-13, 2 ** -126])
def test_pytdx_cn_rejects_non_exact_numeric_values(monkeypatch, bad) -> None:
    _patch_cn(monkeypatch, [_cn_bar(volume=bad)])
    with pytest.raises(data_sources.TdxProviderDataError):
        data_sources.fetch_tdx_klines(
            symbol="sz.000001",
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 8, 1),
            market="cn",
            instrument="stock",
            max_retry=1,
            max_bars=800,
        )


def test_pytdx_cn_numeric_boundary_covers_index_without_changing_hk(monkeypatch) -> None:
    _patch_cn(monkeypatch, [_cn_bar(volume=data_sources.TDX_CN_ZERO_SENTINEL)])
    rows = data_sources.fetch_tdx_klines(
        symbol="sh.000001",
        base_level="5M",
        start_dt=datetime(2026, 7, 1),
        end_dt_exclusive=datetime(2026, 8, 1),
        market="cn",
        instrument="index",
        max_retry=1,
        max_bars=800,
    )
    assert rows[0]["volume"] == 0.0

    class _ExApi:
        def get_instrument_bars(self, **kwargs):
            return [_cn_bar(volume=1e-13)]

        def disconnect(self):
            pass

    monkeypatch.setattr(data_sources, "_load_pytdx_exhq", lambda: (object, _Params))
    monkeypatch.setattr(data_sources, "_connect_tdx_ex", lambda max_retry: _ExApi())
    hk_rows = data_sources.fetch_tdx_klines(
        symbol="HK.00001",
        base_level="5M",
        start_dt=datetime(2026, 7, 1),
        end_dt_exclusive=datetime(2026, 8, 1),
        market="hk",
        instrument="stock",
        max_retry=1,
        max_bars=800,
    )
    assert hk_rows[0]["volume"] == 1e-13


def _cache_payload(path: Path, symbol: str, *, volume: object = 1.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "symbol": symbol,
                "base_level": "5M",
                "bar_time_semantics": "end",
                "market": "cn_sh_sz",
                "rows": [
                    {
                        "time": "2026-07-30 15:00:00",
                        "open": 10.0,
                        "high": 10.2,
                        "low": 9.9,
                        "close": 10.1,
                        "volume": volume,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def test_cache_health_reads_each_expected_file_once_and_rejects_bad_rows(tmp_path: Path, monkeypatch) -> None:
    cache = tmp_path / "cache"
    path = cache / "5M" / "sh_600000.json"
    _cache_payload(path, "sh.600000")
    read_count = {"value": 0}
    original = Path.read_bytes

    def counted(self: Path):
        if self == path:
            read_count["value"] += 1
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", counted)
    health = inspect_cache_health(cache_root=cache, symbols=["sh.600000"], min_rows=1)
    assert health["passed"] is True
    assert health["read_count"] == 1
    assert read_count["value"] == 1

    _cache_payload(path, "sh.600000", volume=1e-13)
    health = inspect_cache_health(cache_root=cache, symbols=["sh.600000"], min_rows=1)
    assert health["passed"] is False
    assert health["failure_symbols"] == ["sh.600000"]


def test_cache_health_rejects_metadata_that_would_bypass_cn_grid(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "5M" / "sh_600000.json"
    _cache_payload(path, "sh.600000")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["market"] = "us"
    path.write_text(json.dumps(payload), encoding="utf-8")
    health = inspect_cache_health(cache_root=tmp_path / "cache", symbols=["sh.600000"], min_rows=1)
    assert health["passed"] is False
    assert "market metadata mismatch" in health["files"][0]["reason"]


def test_supervisor_preflight_persists_cache_report_and_fails_closed(tmp_path: Path) -> None:
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsh.600000,A\n", encoding="utf-8")
    cache_root = tmp_path / "cache"
    _cache_payload(cache_root / "5M" / "sh_600000.json", "sh.600000", volume=1e-13)
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    rust_bin = tmp_path / "seg_runner.exe"
    rust_bin.write_bytes(b"fixture")
    child = tmp_path / "child.py"
    child.write_text("pass\n", encoding="utf-8")
    args = SimpleNamespace(
        child_script=child,
        config=config,
        universe_csv=universe,
        rust_bin=rust_bin,
        cache_root=cache_root,
        production_config_loaded=True,
        telegram_enabled=False,
        historical_ledger_enabled=False,
        historical_ledger_bootstrap=False,
        no_send=True,
        state_root=tmp_path / "state",
        expected_stock_count=1,
        cache_base_level="5M",
        expected_cache_inventory=None,
    )
    report = tmp_path / "cache_preflight.json"
    with pytest.raises(RuntimeError, match="cache_structure"):
        supervisor._preflight(args, require_telegram=False, cache_preflight_path=report)
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "a_share_cache_health_v1"
    assert payload["passed"] is False


def _repair_fixture(tmp_path: Path) -> tuple[dict[str, object], Path, bytes, bytes]:
    cache_root = tmp_path / "cache"
    _cache_payload(cache_root / "5M" / "sh_600000.json", "sh.600000", volume=data_sources.TDX_CN_ZERO_SENTINEL)
    _cache_payload(cache_root / "5M" / "sz_000001.json", "sz.000001", volume=1.0)
    _cache_payload(cache_root / "5M" / "sz_000002.json", "sz.000002", volume=1.0)
    good_path = cache_root / "5M" / "sz_000002.json"
    good_before = good_path.read_bytes()
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({"status": "FAILED"}), encoding="utf-8")
    (source / "scan_results.json").write_text(
        json.dumps(
            {
                "results": [
                    {"symbol": "sh.600000", "ok": False, "failure_code": "invalid_kline", "reason": "sentinel"},
                    {"symbol": "sz.000001", "ok": False, "failure_code": "invalid_kline", "reason": "topup"},
                    {"symbol": "sz.000002", "ok": True, "failure_code": "ok"},
                ]
            }
        ),
        encoding="utf-8",
    )
    plan = build_repair_plan(
        source,
        cache_root=cache_root,
        expected_count=2,
        expected_legacy_sentinel_count=1,
        expected_clean_prior_topup_count=1,
        strict_source=False,
    )
    return plan, good_path, good_before, (cache_root / "5M" / "sh_600000.json").read_bytes()


def _replacement_rows(**kwargs):
    return [
        {"time": "2026-07-30 14:55:00", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 100.0},
        {"time": "2026-07-30 15:00:00", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 1.0},
    ]


def test_repair_dry_run_apply_rollback_is_atomic_and_idempotent(tmp_path: Path, monkeypatch) -> None:
    plan, good_path, good_before, sentinel_before = _repair_fixture(tmp_path)
    repaired_path = tmp_path / "cache" / "5M" / "sz_000001.json"
    repaired_before = repaired_path.read_bytes()
    manifest = tmp_path / "repair.json"
    dry = dry_run_repair(plan, manifest_path=manifest)
    assert dry["status"] == "DRY_RUN"
    assert good_path.read_bytes() == good_before
    monkeypatch.setattr("a_share.repair_kline_cache.fetch_symbol_klines", lambda **kwargs: _replacement_rows())
    applied = apply_repair(
        plan,
        manifest_path=manifest,
        staging_root=tmp_path / "staging",
        quarantine_root=tmp_path / "quarantine",
        lock_path=tmp_path / "repair.lock",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 31),
        min_rows=2,
    )
    assert applied["status"] == "APPLIED"
    assert repaired_path.read_bytes() != repaired_before
    assert good_path.read_bytes() == good_before
    assert (tmp_path / "quarantine" / "5M").exists()
    assert apply_repair(
        plan,
        manifest_path=manifest,
        staging_root=tmp_path / "staging",
        quarantine_root=tmp_path / "quarantine",
        lock_path=tmp_path / "repair.lock",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 31),
        min_rows=2,
    )["status"] == "APPLIED"
    rolled = rollback_repair(manifest, lock_path=tmp_path / "repair.lock")
    assert rolled["status"] == "ROLLED_BACK"
    assert good_path.read_bytes() == good_before
    assert repaired_path.read_bytes() == repaired_before
    assert (tmp_path / "cache" / "5M" / "sh_600000.json").read_bytes() == sentinel_before
    assert rollback_repair(manifest, lock_path=tmp_path / "repair.lock")["status"] == "ROLLED_BACK"


def test_repair_sha_drift_and_fetch_failure_leave_active_cache_untouched(tmp_path: Path, monkeypatch) -> None:
    plan, good_path, good_before, _ = _repair_fixture(tmp_path)
    drift_path = Path(str(plan["targets"][0]["cache_path"]))
    drift_path.write_bytes(drift_path.read_bytes() + b"drift")
    with pytest.raises(RepairError, match="source_cache_sha_drift"):
        apply_repair(
            plan,
            manifest_path=tmp_path / "repair.json",
            staging_root=tmp_path / "staging",
            quarantine_root=tmp_path / "quarantine",
            lock_path=tmp_path / "repair.lock",
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 31),
            min_rows=2,
        )
    assert good_path.read_bytes() == good_before

    plan, good_path, good_before, _ = _repair_fixture(tmp_path / "failure")
    calls = {"count": 0}

    def failing(**kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("fixture fetch failed")
        return _replacement_rows()

    monkeypatch.setattr("a_share.repair_kline_cache.fetch_symbol_klines", failing)
    with pytest.raises(RuntimeError, match="fixture fetch failed"):
        apply_repair(
            plan,
            manifest_path=tmp_path / "failure" / "repair.json",
            staging_root=tmp_path / "failure" / "staging",
            quarantine_root=tmp_path / "failure" / "quarantine",
            lock_path=tmp_path / "failure" / "repair.lock",
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 31),
            min_rows=2,
        )
    assert good_path.read_bytes() == good_before


def test_repair_legacy_classification_is_exact_and_source_manifest_paths_are_relative(tmp_path: Path) -> None:
    tiny = tmp_path / "tiny.json"
    _cache_payload(tiny, "sh.600000", volume=1e-13)
    assert classify_repair_target(tiny) == "clean_prior_topup"

    run = tmp_path / "run"
    (run / "child").mkdir(parents=True)
    (run / "manifest.json").write_text(
        json.dumps({"status": "FAILED", "results": "child/child_manifest.json"}),
        encoding="utf-8",
    )
    (run / "child" / "child_manifest.json").write_text(
        json.dumps({"files": {"results": "scan_results.json"}}),
        encoding="utf-8",
    )
    (run / "child" / "scan_results.json").write_text("[]", encoding="utf-8")
    _, result_path = _source_paths(run)
    assert result_path == run / "child" / "scan_results.json"

def test_severe_symbols_remain_fail_closed_with_structured_diagnostics() -> None:
    fixture = json.loads(
        (ROOT / "tests" / "fixtures" / "a_share_severe_official_failure_diagnostics.json").read_text(encoding="utf-8")
    )
    for row in fixture["failures"]:
        diagnostics = build_official_failure_diagnostics(
            row["symbol"],
            OfficialAnalysisError(row["reason"]),
            stage=row["stage"],
            severe=True,
        )
        assert diagnostics["symbol"] == row["symbol"]
        assert diagnostics["severe"] is True
        assert diagnostics["fail_closed"] is True
        assert diagnostics["same_level_rules"] == "unchanged"
        assert diagnostics["final_walk_rules"] == "unchanged"
        assert diagnostics["quality_gate"] == "unchanged"
