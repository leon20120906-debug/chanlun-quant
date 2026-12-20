from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner import scanner  # noqa: E402
from chan_recursive_engine.a_share.kline_cache import KlineBatch  # noqa: E402


TAIL_REASONS = (
    "no_hard_clean_structural_completion_path_in_source_closure",
    "verified_source_closure_scope_unresolved",
)


def _row(time_text: str, close: float) -> dict[str, Any]:
    return {"symbol": "sh.600015", "time": time_text, "open": close,
        "high": close + 0.1, "low": close - 0.1, "close": close, "volume": 1000}


def _batch(
    rows: list[dict[str, Any]],
    provider: str,
    *,
    requested_start: str = "2025-03-17T00:00:00",
    requested_end: str = "2026-07-31T00:00:00",
) -> KlineBatch:
    return KlineBatch(rows, {"provider": provider, "price_adjustment": "unadjusted",
        "volume_unit": "shares", "bar_time_semantics": "end",
        "requested_range": {"start": requested_start,
            "end_exclusive": requested_end}})


def _base_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    day = datetime(2026, 2, 2)
    while len(rows) < 816:
        if day.weekday() < 5:
            for hour, minute in ((9, 35), (13, 5)):
                anchor = day.replace(hour=hour, minute=minute)
                for offset in range(24):
                    rows.append(_row(
                        (anchor + timedelta(minutes=5 * offset)).strftime("%Y-%m-%d %H:%M:%S"),
                        10.0,
                    ))
        day += timedelta(days=1)
    rows.append(_row("2026-07-30 15:00:00", 10.1))
    return rows


def _scope_failure(
    tail_reason: str,
    *,
    level: str = "L0",
) -> scanner.OfficialAnalysisError:
    failure = scanner.OfficialAnalysisError("official_sidepath_contract_failed: no_internal_residual")
    failure.failure_context = {
        "contract_validation": {"passed": False, "errors": [
            f"{level}: V26 tail window unresolved: scope_unresolved: {tail_reason}",
            "quality gate structural validation failed"]},
        "tail_windows": {level: {"status": "scope_unresolved", "reason": tail_reason}},
    }
    return failure


def _analysis(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"official_engine": "fixture", "bsp_rules_revision": "fixture",
        "level_counts": {}, "contract_validation": {"passed": True, "errors": []},
        "event_bundle": {}, "signal_status": "ok", "signal_failures": {},
        "prospective_tail_diagnostics": {}, "coverage": {}, "l0_signal_bundle": {},
        "l0_watch_bundle": {}, "l0_end_state_proposal": {},
        "source_scope": {"scope": "configured_current_input", "first_time": rows[0]["time"],
            "last_time": rows[-1]["time"], "input_bar_count": len(rows),
            "instrument_lifetime_claimed": False}}


def _config(tmp_path: Path, *, refresh: bool = True) -> dict[str, Any]:
    return {"cache_root": str(tmp_path / "cache"), "end_date": "2026-07-30",
        "lookback_days": 183, "structural_history_recovery_lookback_days": 500,
        "upper_structural_history_recovery_lookback_days": 1000,
        "upper_structural_history_recovery_max_bars": 40000,
        "max_bars": 20000,
        "base_level": "5M", "bar_time_semantics": "end", "market": "cn_sh_sz",
        "data_source": "tdx", "fallback_data_source": "baostock",
        "refresh": refresh, "min_kline_count": 800, "require_trade_date_match": True,
        "require_session_close": True, "session_close_min_time": "15:00:00",
        "recommendation_level": "L0", "watch_n": 0,
        "rust_bin": str(tmp_path / "seg_runner.exe"),
        "_now": datetime(2026, 7, 30, 15, 1)}


def _eligible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")
    monkeypatch.setattr(scanner.l0_whole_priority, "rule_configuration", lambda: {
        "ruleset": "ver9", "endpoint_policy": "legacy_compatible", "rule_version": "fixture-v54"})


@pytest.mark.parametrize("tail_reason", TAIL_REASONS)
def test_scope_unresolved_recovers_once_and_binds_expanded_input(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tail_reason: str,
) -> None:
    _eligible(monkeypatch)
    base_rows = _base_rows()
    base = _batch(base_rows, "tdx")
    expanded = _batch([_row("2025-03-18 09:35:00", 8), *base_rows[:-1],
        _row("2026-07-30 15:00:00", 11.1)], "tdx")
    loads: list[dict[str, Any]] = []
    analyses: list[dict[str, Any]] = []

    def load(**kwargs: Any):
        loads.append(dict(kwargs))
        return expanded if kwargs.get("force_full_range_refresh") else base

    def analyze(**kwargs: Any):
        analyses.append(dict(kwargs))
        if len(analyses) == 1:
            raise _scope_failure(tail_reason)
        return _analysis(list(kwargs["klines"]))

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    monkeypatch.setattr(scanner, "l0_recommendation_candidates", lambda *args, **kwargs: [])
    result = scanner.scan_symbol(stock={"symbol": "sh.600015", "name": "华夏银行"}, config=_config(tmp_path))

    assert result["ok"] is True and len(loads) == len(analyses) == 2
    assert loads[1]["force_full_range_refresh"] is True
    assert loads[1]["start_dt"] < loads[0]["start_dt"]
    assert {k: v for k, v in analyses[0].items() if k != "klines"} == {
        k: v for k, v in analyses[1].items() if k != "klines"}
    assert (result["kline_count"], result["latest_close"]) == (len(expanded), 11.1)
    assert result["data_provenance"]["provider"] == "tdx"
    assert result["source_scope"]["configured_lookback_days"] == 500
    assert result["source_scope"]["instrument_lifetime_claimed"] is False
    recovery = result["history_recovery"]
    assert recovery["attempt_count"] == 1 and recovery["adopted"] is True
    assert recovery["trigger"]["reason"] == tail_reason
    assert (recovery["base_input_bar_count"], recovery["expanded_input_bar_count"]) == (
        len(base), len(expanded))
    stored = scanner.load_cached_klines(tmp_path / "cache", "sh.600015", "5M")
    assert len(stored) == len(expanded) and stored[0]["time"] == expanded[0]["time"]


def test_l1_second_scope_failure_recovers_once_with_upper_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    _eligible(monkeypatch)
    base_rows = _base_rows()
    base = _batch(base_rows, "tdx")
    expanded = _batch([
        _row("2025-03-18 09:35:00", 8),
        *base_rows[:-1],
        _row("2026-07-30 15:00:00", 11.1),
    ], "tdx")
    upper = _batch([
        _row("2023-11-06 09:35:00", 6),
        _row("2024-06-03 09:35:00", 7),
        *expanded,
    ], "tdx", requested_start="2023-10-01T00:00:00")
    loads: list[dict[str, Any]] = []
    analyses: list[dict[str, Any]] = []

    def load(**kwargs: Any):
        loads.append(dict(kwargs))
        if not kwargs.get("force_full_range_refresh"):
            return base
        return upper if kwargs["config"].get("max_bars") == 40000 else expanded

    def analyze(**kwargs: Any):
        analyses.append(dict(kwargs))
        if len(analyses) == 1:
            raise _scope_failure(TAIL_REASONS[0], level="L0")
        if len(analyses) == 2:
            raise _scope_failure(TAIL_REASONS[1], level="L1")
        return _analysis(list(kwargs["klines"]))

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    monkeypatch.setattr(scanner, "l0_recommendation_candidates", lambda *args, **kwargs: [])
    result = scanner.scan_symbol(
        stock={"symbol": "sh.600015", "name": "华夏银行"},
        config=_config(tmp_path),
    )

    assert result["ok"] is True and len(loads) == len(analyses) == 3
    assert loads[2]["config"]["max_bars"] == 40000
    assert loads[2]["start_dt"] < loads[1]["start_dt"]
    assert result["kline_count"] == len(upper)
    assert result["source_scope"]["configured_lookback_days"] == 1000
    recovery = result["history_recovery"]
    assert recovery["attempt_count"] == 2
    assert recovery["adopted_lookback_days"] == 1000
    assert [attempt["status"] for attempt in recovery["attempts"]] == [
        "analysis_blocked", "analysis_passed"]
    assert recovery["attempts"][1]["trigger"]["level"] == "L1"
    assert recovery["attempts"][1]["max_bars"] == 40000
    assert recovery["upper_adoption_checks"]["covers_all_base_times"] is True
    assert recovery["upper_adoption_checks"]["covers_all_recovery_times"] is True
    stored = scanner.load_cached_klines(
        tmp_path / "cache", "sh.600015", "5M")
    assert len(stored) == len(upper) and stored[0]["time"] == upper[0]["time"]


@pytest.mark.parametrize("second_failure", ["L0", "L2", "unrelated"])
def test_upper_history_requires_exact_second_l1_scope_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    second_failure: str,
) -> None:
    _eligible(monkeypatch)
    base = _batch(_base_rows(), "tdx")
    expanded = _batch([
        _row("2025-03-18 09:35:00", 8),
        *base,
    ], "tdx")
    loads = 0
    analyses = 0

    def load(**kwargs: Any):
        nonlocal loads
        loads += 1
        assert loads <= 2
        return expanded if kwargs.get("force_full_range_refresh") else base

    def analyze(**kwargs: Any):
        nonlocal analyses
        analyses += 1
        if analyses == 1:
            raise _scope_failure(TAIL_REASONS[0], level="L0")
        if second_failure == "unrelated":
            raise scanner.OfficialAnalysisError("official_bsp_unavailable: fixture")
        raise _scope_failure(TAIL_REASONS[1], level=second_failure)

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    result = scanner.scan_symbol(
        stock={"symbol": "sh.600015"}, config=_config(tmp_path))

    assert result["ok"] is False and loads == analyses == 2
    recovery = result["official_failure_diagnostics"]["failure_context"][
        "history_recovery"]
    assert recovery["attempt_count"] == 1
    assert len(recovery["attempts"]) == 1


def test_upper_history_rejects_missing_recovery_timestamp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    _eligible(monkeypatch)
    base = _batch(_base_rows(), "tdx")
    expanded = _batch([
        _row("2025-03-18 09:35:00", 8),
        *base,
    ], "tdx")
    upper = _batch([
        _row("2023-11-06 09:35:00", 5),
        _row("2024-01-08 09:35:00", 6),
        _row("2024-06-03 09:35:00", 7),
        *expanded[:10],
        *expanded[11:],
    ], "tdx", requested_start="2023-10-01T00:00:00")
    loads = 0
    analyses = 0

    def load(**kwargs: Any):
        nonlocal loads
        loads += 1
        if loads == 1:
            return base
        return expanded if loads == 2 else upper

    def analyze(**kwargs: Any):
        nonlocal analyses
        analyses += 1
        if analyses == 1:
            raise _scope_failure(TAIL_REASONS[0], level="L0")
        if analyses == 2:
            raise _scope_failure(TAIL_REASONS[1], level="L1")
        raise AssertionError("upper analysis must not run after an adoption-gate failure")

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    result = scanner.scan_symbol(
        stock={"symbol": "sh.600015"}, config=_config(tmp_path))

    assert result["ok"] is False and loads == 3 and analyses == 2
    recovery = result["official_failure_diagnostics"]["failure_context"][
        "history_recovery"]
    assert recovery["attempt_count"] == 2
    assert recovery["attempts"][1]["status"] == "adoption_failed"
    assert recovery["upper_adoption_checks"]["covers_all_recovery_times"] is False
    assert not (tmp_path / "cache" / "5M" / "sh_600015.json").exists()


def test_upper_transport_failure_remains_typed_and_uses_outer_three_attempts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    _eligible(monkeypatch)
    base = _batch(_base_rows(), "tdx")
    expanded = _batch([
        _row("2025-03-18 09:35:00", 8),
        *base,
    ], "tdx")
    upper_fetches = 0

    def load(**kwargs: Any):
        nonlocal upper_fetches
        if not kwargs.get("force_full_range_refresh"):
            return base
        if kwargs["config"].get("max_bars") != 40000:
            return expanded
        upper_fetches += 1
        raise scanner.TdxTransportError("fixture transport failure")

    def analyze(**kwargs: Any):
        if len(kwargs["klines"]) == len(base):
            raise _scope_failure(TAIL_REASONS[0], level="L0")
        raise _scope_failure(TAIL_REASONS[1], level="L1")

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    config = _config(tmp_path)
    config.update(scan_max_attempts=3, scan_retry_backoff_seconds=0)
    result = scanner._scan_one_with_retry(
        stock={"symbol": "sh.600015"},
        config=config,
        fetcher=None,
        progress_callback=None,
    )

    assert upper_fetches == 3 and result["scan_attempts"] == 3
    assert result["failure_code"] == "tdx_transport"
    assert result["failure_class"] == "transient"
    assert {attempt["failure_class"] for attempt in result["attempt_history"]} == {
        "transient"}


@pytest.mark.parametrize("failure_stage", ["upper_analysis", "revision_gate"])
def test_two_tier_evidence_survives_late_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failure_stage: str,
) -> None:
    _eligible(monkeypatch)
    base = _batch(_base_rows(), "tdx")
    expanded = _batch([
        _row("2025-03-18 09:35:00", 8),
        *base,
    ], "tdx")
    upper = _batch([
        _row("2023-11-06 09:35:00", 6),
        _row("2024-06-03 09:35:00", 7),
        *expanded,
    ], "tdx", requested_start="2023-10-01T00:00:00")

    def load(**kwargs: Any):
        if not kwargs.get("force_full_range_refresh"):
            return base
        return upper if kwargs["config"].get("max_bars") == 40000 else expanded

    analyses = 0

    def analyze(**kwargs: Any):
        nonlocal analyses
        analyses += 1
        if analyses == 1:
            raise _scope_failure(TAIL_REASONS[0], level="L0")
        if analyses == 2:
            raise _scope_failure(TAIL_REASONS[1], level="L1")
        if failure_stage == "upper_analysis":
            raise RuntimeError("fixture upper analysis failure")
        return _analysis(list(kwargs["klines"]))

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    config = _config(tmp_path)
    if failure_stage == "revision_gate":
        config["run_revision_expectation"] = {
            "rule_version": "fixture-v54",
            "algorithm_revision": "fixture-algorithm",
            "l0_signal_revision": "fixture-signal",
            "run_revision_id": "fixture-run",
        }
    result = scanner.scan_symbol(
        stock={"symbol": "sh.600015"}, config=config)

    assert result["ok"] is False
    diagnostics = result["official_failure_diagnostics"]
    recovery = diagnostics["failure_context"]["history_recovery"]
    assert recovery["attempt_count"] == 2
    assert recovery["attempts"][0]["status"] == "analysis_blocked"
    if failure_stage == "upper_analysis":
        assert result["failure_class"] == "unknown"
        assert recovery["attempts"][1]["status"] == "analysis_failed"
        assert recovery["attempts"][1]["analysis_failure"]["exception_type"] == (
            "RuntimeError")
    else:
        assert result["failure_code"] == "run_revision_mismatch"
        assert recovery["attempts"][1]["status"] == "analysis_passed"


@pytest.mark.parametrize("mode", ["success", "unrelated_failure"])
def test_normal_or_unrelated_result_does_not_expand(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str,
) -> None:
    _eligible(monkeypatch)
    base = _batch(_base_rows(), "tdx")
    loads = 0

    def load(**kwargs: Any):
        nonlocal loads
        loads += 1
        assert kwargs.get("force_full_range_refresh") is not True
        return base

    def analyze(**kwargs: Any):
        if mode == "success":
            return _analysis(list(kwargs["klines"]))
        raise scanner.OfficialAnalysisError("official_bsp_unavailable: fixture")

    monkeypatch.setattr(scanner, "_load_rows", load)
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    monkeypatch.setattr(scanner, "l0_recommendation_candidates", lambda *args, **kwargs: [])
    result = scanner.scan_symbol(stock={"symbol": "sh.600015"}, config=_config(tmp_path))
    assert loads == 1
    assert result["ok"] is (mode == "success")
    assert "history_recovery" not in result


def test_no_refresh_uses_cache_only_and_keeps_original_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    _eligible(monkeypatch)
    base = _batch(_base_rows(), "tdx")
    scanner.write_cached_klines(tmp_path / "cache", "sh.600015", base, base_level="5M")
    network_called = False

    def forbidden(**kwargs: Any):
        nonlocal network_called
        network_called = True
        raise AssertionError("offline recovery must not fetch")

    monkeypatch.setattr(scanner, "fetch_symbol_klines", forbidden)
    monkeypatch.setattr(scanner, "analyze_official_snapshot",
        lambda **kwargs: (_ for _ in ()).throw(_scope_failure(TAIL_REASONS[0])))
    result = scanner.scan_symbol(stock={"symbol": "sh.600015"},
        config=_config(tmp_path, refresh=False))

    assert result["ok"] is False and network_called is False
    recovery = result["official_failure_diagnostics"]["failure_context"]["history_recovery"]
    assert recovery["attempt_count"] == 1 and recovery["adopted"] is False
    assert recovery["reason"] == "expanded_input_not_earlier_or_larger"


def test_force_full_refresh_does_not_replace_warm_cache_before_adoption(tmp_path: Path) -> None:
    cache_root = tmp_path / "cache"
    scanner.write_cached_klines(cache_root, "sh.600015",
        _batch([_row("2026-07-29 15:00:00", 99)], "old"), base_level="5M")
    cache_path = cache_root / "5M" / "sh_600015.json"
    before = cache_path.read_bytes()
    captured: dict[str, datetime] = {}

    def fetch(**kwargs: Any):
        captured["start_dt"] = kwargs["start_dt"]
        return [_row("2025-03-18 09:35:00", 8), *_base_rows()]

    requested_start = datetime(2025, 3, 17)
    rows = scanner._load_rows(symbol="sh.600015", config={"cache_root": str(cache_root),
        "base_level": "5M", "bar_time_semantics": "end", "market": "cn_sh_sz",
        "refresh": True, "min_kline_count": 800}, start_dt=requested_start,
        end_dt_exclusive=datetime(2026, 7, 31), fetcher=fetch, force_full_range_refresh=True)
    assert captured["start_dt"] == requested_start
    assert rows[0]["time"] == "2025-03-18 09:35:00"
    assert rows[-1]["time"] == "2026-07-30 15:00:00"
    assert cache_path.read_bytes() == before
    stored = scanner.load_cached_klines(cache_root, "sh.600015", "5M")
    assert [row["time"] for row in stored] == ["2026-07-29 15:00:00"]


def test_daily_config_keeps_183_and_enables_500_day_recovery() -> None:
    config = json.loads((ROOT / "rust_core" / "config" / "a_share_daily_scanner.json").read_text(encoding="utf-8"))
    assert config["lookback_days"] == 183
    assert config["structural_history_recovery_lookback_days"] == 500
    assert config["upper_structural_history_recovery_lookback_days"] == 1000
    assert config["upper_structural_history_recovery_max_bars"] == 40000

