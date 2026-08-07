from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

import a_share_scanner.major_indices as major  # noqa: E402
from a_share_scanner import scanner  # noqa: E402


CALENDAR = ROOT / "rust_core" / "config" / "a_share_trading_calendar_2026.json"
CONFIG = ROOT / "rust_core" / "config" / "a_share_major_indices_daily.json"
RUST_BIN = ROOT / "rust_core" / "target" / "release" / "seg_runner.exe"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _rows(include_future: bool = False) -> list[dict]:
    rows = [
        {"time": "2026-08-03 14:58:00", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 10},
        {"time": "2026-08-03 14:59:00", "open": 10.1, "high": 10.3, "low": 10.0, "close": 10.2, "volume": 10},
        {"time": "2026-08-03 15:00:00", "open": 10.2, "high": 10.4, "low": 10.1, "close": 10.3, "volume": 10},
    ]
    if include_future:
        rows.append({"time": "2026-08-04 09:31:00", "open": 10.3, "high": 10.5, "low": 10.2, "close": 10.4, "volume": 10})
    return rows


def _rows_for_day(day: str) -> list[dict]:
    return [
        {"time": f"{day} 14:58:00", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 10},
        {"time": f"{day} 14:59:00", "open": 10.1, "high": 10.3, "low": 10.0, "close": 10.2, "volume": 10},
        {"time": f"{day} 15:00:00", "open": 10.2, "high": 10.4, "low": 10.1, "close": 10.3, "volume": 10},
    ]


def _analysis(**kwargs):
    levels = {
        level: {"segments": []}
        for level in major.LEVELS
    }
    levels["L0"]["segments"] = [
        {"idx": 1, "t1": "2026-08-03 14:58:00", "t2": "2026-08-03 15:00:00", "p1": 10.0, "p2": 10.3, "is_sure": True}
    ]
    return {
        "official_engine": "sidepath_same_level",
        "structure_bundle": {
            "schema_version": "a_share_official_structure_bundle_v1",
            "official_engine": "sidepath_same_level",
            "symbol": kwargs.get("symbol"),
            "base_level": "1M",
            "levels": levels,
            "centers_by_level": {"L0": [{"zd": 10.0, "zg": 10.2, "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE", "is_sure": True}], "L1": []},
            "contract_validation": {"passed": True, "errors": []},
            "bsp": {"status": "ok", "events": [], "prospective_tail_setups": []},
        },
    }


def _config(tmp_path: Path) -> dict:
    config = major.load_major_indices_config(CONFIG)
    config.update(
        {
            "trading_calendar": str(CALENDAR),
            "cache_root": str(tmp_path / "cache"),
            "runtime_root": str(tmp_path / "runtime"),
            "output_root": str(tmp_path / "output"),
            "state_root": str(tmp_path / "state"),
            "min_kline_count": 1,
            "rust_bin": str(RUST_BIN),
        }
    )
    return config


def test_fixed_eight_index_contract_and_index_data_entry(monkeypatch, tmp_path):
    assert major.INDEX_SYMBOLS == (
        "sh.000001", "sz.399001", "sz.399006", "sh.000688",
        "sh.000300", "sh.000905", "sh.000852", "sh.000016",
    )
    seen: list[dict] = []

    def fetcher(**kwargs):
        seen.append(kwargs)
        return _rows()

    result = major.fetch_index_klines(
        symbol="sh.000001",
        start_dt=major.datetime(2026, 7, 1),
        end_dt_exclusive=major.datetime(2026, 8, 4),
        fetcher=fetcher,
    )
    assert len(result) == 3
    assert seen[0]["instrument"] == "index"
    assert seen[0]["base_level"] == "1M"
    assert major.index_cache_path(tmp_path, "sh.000001").name == "sh_000001.json"


def test_closed_fetch_alias_keeps_close_options_out_of_cache_loader(tmp_path):
    rows, last = major.fetch_index_closed_klines(
        symbol="sh.000001",
        trade_date="2026-08-03",
        cache_root=tmp_path / "cache",
        session_close="15:00:00",
        bar_time_semantics="end",
        fetcher=lambda **kwargs: _rows(include_future=True),
    )
    assert len(rows) == 3
    assert last == "2026-08-03 15:00:00"


def test_automatic_date_resolution_and_explicit_open_future_fail_closed(tmp_path):
    config = _config(tmp_path)
    before_close = datetime(2026, 8, 4, 11, 0, tzinfo=SHANGHAI)
    with pytest.raises(major.MajorIndexError, match="session_not_closed"):
        major.resolve_major_index_trade_date(major.TradingCalendar(str(CALENDAR)), "2026-08-04", now=before_close)
    target, reason = major.resolve_major_index_trade_date(major.TradingCalendar(str(CALENDAR)), None, now=before_close)
    assert target == "2026-08-03"
    assert reason == "latest_closed_open"
    failed = major.run_major_indices_daily(config=config, trade_date="2026-08-05", no_refresh=True, run_id="future")
    assert failed["status"] == "FAILED_PREFLIGHT"
    assert "future" in failed["reason"]


def test_automatic_date_resolution_fails_closed_on_calendar_gap(monkeypatch, tmp_path):
    class GapCalendar:
        def status(self, value):
            current = value if isinstance(value, date) else date.fromisoformat(str(value))
            if current == date(2026, 8, 3):
                return "UNKNOWN"
            return "CLOSED"

    with pytest.raises(major.MajorIndexError, match="calendar_unknown_fail_closed"):
        major.resolve_major_index_trade_date(
            GapCalendar(),
            None,
            now=datetime(2026, 8, 4, 11, 0, tzinfo=SHANGHAI),
        )

    monkeypatch.setattr(major, "TradingCalendar", lambda path: GapCalendar())
    manifest = major.run_major_indices_daily(
        config=_config(tmp_path),
        trade_date=None,
        run_id="calendar-gap",
        now=datetime(2026, 8, 4, 11, 0, tzinfo=SHANGHAI),
    )
    assert manifest["status"] == "FAILED_PREFLIGHT"
    assert manifest["reason"].startswith("calendar_unknown_fail_closed")


def test_index_ohlc_boundary_normalization_is_narrow_and_audited(tmp_path):
    rows = _rows()
    rows[1] = {**rows[1], "open": 10000.005, "high": 10000.005, "low": 10000.005, "close": 9999.995}
    audit: list[dict] = []
    normalized = major._normalize_index_rows(rows, symbol="sh.000001", bar_time_semantics="end", normalization_audit=audit)
    assert normalized[1]["low"] == pytest.approx(normalized[1]["close"])
    assert len(audit) == 1
    assert audit[0]["field"] == "low"
    assert audit[0]["reason"] == "single_field_ohlc_boundary_epsilon"

    cache_root = tmp_path / "cache"
    major.load_or_fetch_index_klines(
        symbol="sh.000001",
        cache_root=cache_root,
        start_dt=datetime(2026, 8, 3),
        end_dt_exclusive=datetime(2026, 8, 4),
        fetcher=lambda **kwargs: rows,
        normalization_audit=[],
    )
    payload = json.loads(major.index_cache_path(cache_root, "sh.000001").read_text(encoding="utf-8"))
    assert payload["normalization_count"] == 1
    assert len(payload["normalization_audit"]) == 1
    assert payload["normalization_policy"]["mode"] == "single_field_ohlc_boundary_epsilon_only"

    substantive = [{**rows[0], "open": 100.0, "high": 100.0, "low": 102.0, "close": 99.0}]
    with pytest.raises(major.IndexDataError, match="invalid_index_kline"):
        major._normalize_index_rows(substantive, symbol="sh.000001", bar_time_semantics="end")


def test_production_preflight_requires_tdx_index_1m(tmp_path):
    config = _config(tmp_path)
    config["data_source"] = "vendor"
    with pytest.raises(major.MajorIndexError, match="data_source"):
        major.run_major_indices_daily(config=config, trade_date="2026-08-03", no_refresh=True, run_id="bad-source")


def test_cache_window_clip_matured_incremental_matches_clean_full(tmp_path):
    start = datetime(2026, 8, 2)
    end = datetime(2026, 8, 4)
    matured = _rows_for_day("2026-08-01") + _rows_for_day("2026-08-03")
    incremental = _rows_for_day("2026-08-02") + _rows_for_day("2026-08-03")
    fetcher_calls = []

    def fetch_incremental(**kwargs):
        fetcher_calls.append(kwargs)
        return incremental

    cached_path = major.index_cache_path(tmp_path / "matured", "sh.000001")
    cached_path.parent.mkdir(parents=True)
    major._write_index_cache(cached_path, symbol="sh.000001", rows=matured, bar_time_semantics="end")
    from_matured = major.load_or_fetch_index_klines(symbol="sh.000001", cache_root=tmp_path / "matured", start_dt=start, end_dt_exclusive=end, refresh=True, fetcher=fetch_incremental)
    clean = major.load_or_fetch_index_klines(symbol="sh.000001", cache_root=tmp_path / "clean", start_dt=start, end_dt_exclusive=end, refresh=True, fetcher=lambda **kwargs: incremental)
    assert [row["time"] for row in from_matured] == [row["time"] for row in clean]
    summary_a = major.summarize_structure(spec=major.INDEX_SPECS[0], rows=from_matured, analysis=_analysis(symbol="sh.000001"))
    summary_b = major.summarize_structure(spec=major.INDEX_SPECS[0], rows=clean, analysis=_analysis(symbol="sh.000001"))
    assert summary_a == summary_b
    assert fetcher_calls and fetcher_calls[0]["instrument"] == "index"


def test_closed_date_gate_rejects_future_and_missing_close():
    selected, last = major.select_closed_index_klines(_rows(include_future=True), trade_date="2026-08-03")
    assert len(selected) == 3
    assert last == "2026-08-03 15:00:00"
    with pytest.raises(major.IndexDataError, match="market_session_not_closed"):
        major.select_closed_index_klines(_rows()[:2], trade_date="2026-08-03")
    with pytest.raises(major.IndexDataError):
        major.select_closed_index_klines(list(reversed(_rows())), trade_date="2026-08-03")


def test_current_second_class_is_not_published_without_causal_outbox():
    structure = {
        "bsp": {
            "events": [
                {"bsp_code": "2B", "analysis_lane": "current_growth"},
                {"bsp_code": "2S", "analysis_lane": "historical_morphology"},
            ],
            "prospective_tail_setups": [{"bsp_code": "2B"}],
        }
    }
    zones = major._bsp_zones(structure)
    assert zones["confirmed"] == []
    assert zones["watch"] == []
    assert [row["bsp_code"] for row in zones["history"]] == ["2S"]


def test_official_chain_and_eight_of_eight_gate_markdown_png_and_latest(monkeypatch, tmp_path):
    config = _config(tmp_path)
    calls: list[dict] = []

    def analyzer(**kwargs):
        calls.append(kwargs)
        assert kwargs["base_level"] == "1M"
        assert kwargs["include_structure_bundle"] is True
        assert kwargs["klines"][-1]["closed_at"] == "2026-08-03 15:00:00"
        return _analysis(**kwargs)

    manifest = major.run_major_indices_daily(
        config=config,
        trade_date="2026-08-03",
        fetcher=lambda **kwargs: _rows(include_future=True),
        analyzer=analyzer,
        run_id="ok-run",
    )
    assert manifest["status"] == "SUCCEEDED"
    assert len(calls) == 8
    runtime = Path(manifest["runtime_dir"])
    assert (runtime / "report.md").is_file()
    report = (runtime / "report.md").read_text(encoding="utf-8")
    for heading in ("口径", "市场结构总览", "指数逐节", "限制", "2B/2S", "非自动下单"):
        assert heading in report
    assert (runtime / "overview.png").stat().st_size > 0
    assert len(list((runtime / "charts").glob("*.png"))) == 8
    latest = Path(config["state_root"]) / "latest_success.json"
    public_latest = Path(config["state_root"]).parent / "latest_success.json"
    before = latest.read_bytes()
    public_before = public_latest.read_bytes()

    failed = major.run_major_indices_daily(
        config=config,
        trade_date="2026-08-03",
        fetcher=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("fixture failure")),
        analyzer=analyzer,
        run_id="failed-run",
    )
    assert failed["status"] == "FAILED"
    assert latest.read_bytes() == before
    assert public_latest.read_bytes() == public_before


def test_invalid_official_analyzer_is_single_index_fail_closed(tmp_path):
    config = _config(tmp_path)

    def invalid(**kwargs):
        return {"official_engine": "legacy", "structure_bundle": {}}

    manifest = major.run_major_indices_daily(config=config, trade_date="2026-08-03", fetcher=lambda **kwargs: _rows(include_future=True), analyzer=invalid, run_id="invalid-official")
    assert manifest["status"] == "FAILED"
    assert manifest["gate"]["success_count"] == 0
    assert all("official_gate" in item["reason"] for item in json.loads((Path(manifest["runtime_dir"]) / "analysis.json").read_text(encoding="utf-8"))["results"])


def test_official_gate_does_not_fallback_to_top_level_contract_or_bsp():
    analysis = _analysis(symbol="sh.000001")
    structure = analysis["structure_bundle"]
    structure.pop("contract_validation")
    structure.pop("bsp")
    analysis["contract_validation"] = {"passed": True}
    analysis["bsp"] = {"status": "ok"}
    with pytest.raises(major.MajorIndexError, match="official_gate_contract_failed"):
        major._validate_official_analysis(symbol="sh.000001", analysis=analysis)


def test_artifact_error_is_terminal_and_run_id_reuse_is_rejected(monkeypatch, tmp_path):
    config = _config(tmp_path)
    monkeypatch.setattr(major, "render_structure_chart", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("plot failed")))
    failed = major.run_major_indices_daily(config=config, trade_date="2026-08-03", fetcher=lambda **kwargs: _rows(include_future=True), analyzer=lambda **kwargs: _analysis(**kwargs), run_id="artifact-failure")
    assert failed["status"] == "FAILED_ARTIFACTS"
    manifest_path = Path(failed["runtime_dir"]) / "manifest.json"
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["status"] == "FAILED_ARTIFACTS"
    with pytest.raises(major.MajorIndexError, match="run_id_reuse_rejected"):
        major.run_major_indices_daily(config=config, trade_date="2026-08-03", fetcher=lambda **kwargs: _rows(include_future=True), analyzer=lambda **kwargs: _analysis(**kwargs), run_id="artifact-failure")


def test_runtime_and_output_run_id_directories_are_rejected_even_when_empty(tmp_path):
    config = _config(tmp_path)
    runtime_dir = Path(config["runtime_root"]) / "2026-08-03" / "empty-runtime"
    runtime_dir.mkdir(parents=True)
    with pytest.raises(major.MajorIndexError, match="run_id_reuse_rejected"):
        major.run_major_indices_daily(config=config, trade_date="2026-08-03", run_id="empty-runtime")

    output_dir = Path(config["output_root"]) / "2026-08-03" / "empty-output"
    output_dir.mkdir(parents=True)
    manifest = major.run_major_indices_daily(
        config=config,
        trade_date="2026-08-03",
        fetcher=lambda **kwargs: _rows(include_future=True),
        analyzer=lambda **kwargs: _analysis(**kwargs),
        run_id="empty-output",
    )
    assert manifest["status"] == "FAILED_ARTIFACTS"
    assert "output_run_id_reuse_rejected" in manifest["reason"]


def test_canonical_pointer_failure_does_not_touch_mirror(monkeypatch, tmp_path):
    config = _config(tmp_path)
    canonical = Path(config["state_root"]).parent / "latest_success.json"
    mirror = Path(config["state_root"]) / "latest_success.json"
    original = major._atomic_write_json

    def fail_canonical(path, value):
        if Path(path).resolve() == canonical.resolve():
            raise OSError("canonical pointer fault")
        return original(path, value)

    monkeypatch.setattr(major, "_atomic_write_json", fail_canonical)
    manifest = major.run_major_indices_daily(
        config=config,
        trade_date="2026-08-03",
        fetcher=lambda **kwargs: _rows(include_future=True),
        analyzer=lambda **kwargs: _analysis(**kwargs),
        run_id="canonical-failure",
    )
    assert manifest["status"] == "FAILED_ARTIFACTS"
    assert not canonical.exists()
    assert not mirror.exists()


def test_mirror_pointer_failure_is_warning_after_canonical_success(monkeypatch, tmp_path):
    config = _config(tmp_path)
    canonical = Path(config["state_root"]).parent / "latest_success.json"
    mirror = Path(config["state_root"]) / "latest_success.json"
    original = major._atomic_write_json

    def fail_mirror(path, value):
        if Path(path).resolve() == mirror.resolve():
            raise OSError("mirror pointer fault")
        return original(path, value)

    monkeypatch.setattr(major, "_atomic_write_json", fail_mirror)
    manifest = major.run_major_indices_daily(
        config=config,
        trade_date="2026-08-03",
        fetcher=lambda **kwargs: _rows(include_future=True),
        analyzer=lambda **kwargs: _analysis(**kwargs),
        run_id="mirror-failure",
    )
    assert manifest["status"] == "SUCCEEDED"
    assert manifest["status"] == "SUCCEEDED"
    assert canonical.is_file()
    assert not mirror.exists()
    assert "mirror pointer fault" in manifest["latest_pointer"]["mirror_warning"]


def test_canonical_pointer_sort_key_rejects_trade_date_rollback():
    newer = {"trade_date": "2026-08-03", "run_id": "major_indices_2026-08-03_20260804T120000_aaaaaaaaaa", "published_at": "2026-08-04T12:00:00.000002+08:00"}
    older = {"trade_date": "2026-08-02", "run_id": "major_indices_2026-08-02_20260804T130000_bbbbbbbbbb", "published_at": "2026-08-04T13:00:00.000003+08:00"}
    same_older_run = {"trade_date": "2026-08-03", "run_id": "major_indices_2026-08-03_20260804T110000_cccccccccc", "published_at": "2026-08-04T12:00:00.000001+08:00"}
    same_timestamp_inverse_nonce = {"trade_date": "2026-08-03", "run_id": "major_indices_2026-08-03_20260804T110000_ffffffff", "published_at": "2026-08-04T12:00:00.000002+08:00"}
    assert major._pointer_sort_key(older) < major._pointer_sort_key(newer)
    assert major._pointer_sort_key(same_older_run) < major._pointer_sort_key(newer)
    assert major._pointer_sort_key(same_timestamp_inverse_nonce) > major._pointer_sort_key(newer)


def test_html_reuses_last_closed_and_report_has_chinese_observation(tmp_path):
    summary = major.summarize_structure(spec=major.INDEX_SPECS[0], rows=_rows(), analysis=_analysis(symbol="sh.000001"))
    html = major.build_html_report(trade_date="2026-08-03", results=[{"summary": summary}], last_closed="2026-08-03 15:00:00")
    assert "最后闭合：2026-08-03 15:00:00" in html
    assert "走势判定" in html and "下一交易日观察条件" in html and "不确定性" in html


def test_report_waits_for_boundary_or_direction_confirmation():
    analysis = _analysis(symbol="sh.000001")
    no_direction = major.summarize_structure(spec=major.INDEX_SPECS[0], rows=_rows(), analysis=analysis)
    assert no_direction["close_center_position"] == "上方"
    assert "尚无确认方向" in no_direction["observation"]
    assert "延续最近确认方向" not in no_direction["observation"]

    no_center = _analysis(symbol="sh.000001")
    no_center["structure_bundle"]["centers_by_level"] = {"L0": [], "L1": []}
    waiting = major.summarize_structure(spec=major.INDEX_SPECS[0], rows=_rows(), analysis=no_center)
    assert waiting["close_center_position"] == "未知"
    assert "首次有效边界" in waiting["observation"]
    assert "中枢内部" not in waiting["observation"]
    assert "延续最近确认方向" not in waiting["observation"]

    unknown_direction = _analysis(symbol="sh.000001")
    unknown_direction["structure_bundle"]["levels"]["L1"]["segments"] = [{"idx": 1, "p1": 10.0, "p2": 10.2, "is_sure": True, "direction": "UNKNOWN"}]
    unknown_summary = major.summarize_structure(spec=major.INDEX_SPECS[0], rows=_rows(), analysis=unknown_direction)
    assert "尚无确认方向" in unknown_summary["observation"]
    assert "方向尚未形成" in unknown_summary["trend_judgement"]


def test_plot_time_center_mapping_and_semantic_artists(tmp_path):
    structure = _analysis(symbol="sh.000001")["structure_bundle"]
    structure["levels"]["L0"]["segments"][0]["is_sure"] = False
    structure["centers_by_level"]["L0"][0].update({"start_seg_idx": 1, "end_seg_idx": 1, "start_time": "2099-01-01 00:00:00", "end_time": "2099-01-01 00:01:00", "lifecycle_state": "LIVE_TAIL_OPEN"})
    structure["bsp"]["events"] = [{"bsp_code": "1B", "event_time": "2026-08-03 14:59:00", "event_price": 10.2, "analysis_lane": "current"}]
    output = tmp_path / "chart.png"
    major.render_structure_chart(spec=major.INDEX_SPECS[0], rows=_rows(), structure=structure, output_path=output, dpi=80)
    assert output.stat().st_size > 0
    import matplotlib.image as mpimg
    assert mpimg.imread(output).size > 0
    assert major._center_time_range(structure, "L0", structure["centers_by_level"]["L0"][0]) == ("2026-08-03 14:58:00", "2026-08-03 15:00:00")
    assert major._plot_datetime("2026-08-03 14:58:00").utcoffset().total_seconds() == 8 * 3600


def test_configured_font_families_and_minute_overview_axis(monkeypatch, tmp_path):
    chinese, latin = major._font_properties("Configured CJK", "Configured Latin")
    assert chinese.get_family() == ["Configured CJK"]
    assert latin.get_family() == ["Configured Latin"]

    import matplotlib.dates as mdates

    formats: list[str] = []
    original_formatter = mdates.DateFormatter

    def record_formatter(fmt, *args, **kwargs):
        formats.append(fmt)
        return original_formatter(fmt, *args, **kwargs)

    monkeypatch.setattr(mdates, "DateFormatter", record_formatter)
    structure = _analysis(symbol="sh.000001")["structure_bundle"]
    output = tmp_path / "overview.png"
    major.render_overview_chart(
        results=[{"spec": major.INDEX_SPECS[0], "klines": _rows(), "structure": structure, "summary": {"level_counts": {"L0": 1}}}],
        output_path=output,
        dpi=80,
        font_chinese="Configured CJK",
        font_latin="Configured Latin",
    )
    assert output.stat().st_size > 0
    assert any("%H:%M" in fmt for fmt in formats)


def test_closed_and_unknown_calendar_are_fail_closed(tmp_path):
    config = _config(tmp_path)
    closed = major.run_major_indices_daily(config=config, trade_date="2026-08-02", no_refresh=True, run_id="closed")
    assert closed["status"] == "SKIPPED"
    unknown = major.run_major_indices_daily(config=config, trade_date="2027-01-01", no_refresh=True, run_id="unknown")
    assert unknown["status"] == "FAILED_PREFLIGHT"


def test_scanner_default_contract_does_not_include_structure_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(scanner, "run_rust_l0", lambda *args, **kwargs: {"segments": [{"idx": 1}]})
    monkeypatch.setattr(scanner, "build_l0_to_l4_delivery", lambda *args, **kwargs: {"levels": {"L0": {"segments": [{"idx": 1}]}}})
    monkeypatch.setattr(scanner, "prepare_official_same_level_bundle", lambda bundle: {**bundle, "levels": {**bundle["levels"], "L1": {"segments": []}, "L2": {"segments": []}, "L3": {"segments": []}, "L4": {"segments": []}}})
    monkeypatch.setattr(scanner, "validate_l0_to_l4_sidepath_bundle", lambda bundle: {"passed": True, "errors": []})
    monkeypatch.setattr(scanner, "build_sidepath_signal_payloads", lambda *args, **kwargs: {"signal_status": "ok", "signal_failures": {}, "bsp_events": {"status": "ok", "events": [], "prospective_tail_diagnostics": {"status": "ok"}}})
    rows = [{"time": "2026-08-03 15:00:00", "open": 10, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 1}]
    result = scanner.analyze_official_snapshot(symbol="sh.600000", base_level="5M", klines=rows, rust_bin=tmp_path / "seg_runner.exe")
    assert "structure_bundle" not in result
    enriched = scanner.analyze_official_snapshot(symbol="sh.600000", base_level="5M", klines=rows, rust_bin=tmp_path / "seg_runner.exe", include_structure_bundle=True)
    assert enriched["structure_bundle"]["levels"]
