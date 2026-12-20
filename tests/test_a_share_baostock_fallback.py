from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()
from chan_recursive_engine.a_share import baostock_fallback, kline_cache
from chan_recursive_engine.io import data_sources
from a_share_scanner import scanner

START, END = datetime(2026, 8, 31), datetime(2026, 10, 10)


def _bao_response():
    rows = []
    day = START
    while day < END:
        if day.weekday() < 5:
            for hour, minute in [(9, 35), (13, 5)]:
                anchor = day.replace(hour=hour, minute=minute)
                for i in range(24):
                    dt = anchor + timedelta(minutes=5*i)
                    rows.append([dt.strftime("%Y-%m-%d"), dt.strftime("%Y%m%d%H%M%S")+"000",
                        "sh.600004", "20", "21", "19", "20", "10000", "200000", "3"])
        day += timedelta(days=1)
    return {"status": "SUCCEEDED", "fields": baostock_fallback.FIELDS.split(","),
        "response_adjustflag": "3", "raw_rows": rows, "raw_sha256": "fixture"}


def _primary_rows(price=30):
    return [{"symbol": row[2], "time": datetime.strptime(row[1], "%Y%m%d%H%M%S%f").isoformat(sep=" "),
             "open": price, "high": price+1, "low": price-1, "close": price, "volume": 100}
            for row in _bao_response()["raw_rows"]]


def _config(tmp_path):
    return {"cache_root": str(tmp_path / "cache"), "end_date": "2026-10-09", "refresh": True,
        "data_source": "tdx", "fallback_data_source": "baostock", "min_kline_count": 800,
        "lookback_days": 40, "recommendation_level": "L0", "watch_n": 0, "strict_production_gate": True}


def _cache(tmp_path, provider="tdx"):
    batch = kline_cache.KlineBatch(_primary_rows(99), {"provider": provider, "price_adjustment": "unadjusted",
        "volume_unit": "shares", "bar_time_semantics": "end"})
    return kline_cache.write_cached_klines(tmp_path / "cache", "sh.600004", batch)


def _mock_bao(monkeypatch, tmp_path, response, primary_calls=None):
    calls = []
    def fetch(**kwargs):
        if primary_calls is not None:
            assert len(primary_calls) == 3
        calls.append(kwargs)
        receipt = tmp_path / "baostock_raw.json"
        receipt.write_text(json.dumps(response), encoding="utf-8")
        return response, receipt
    monkeypatch.setattr(baostock_fallback, "fetch_baostock_response", fetch)
    return calls


def _exhausted_invalid_primary(**_):
    failure = kline_cache.KlineValidationError(
        "invalid_5m_end_time: expected 13:05, got 13:00"
    )
    failure.failure_context = {
        "endpoint_recovery": {"exhausted": True, "attempt_count": 3}
    }
    raise failure


def test_exhausted_1300_uses_whole_baostock_batch_and_one_authoritative_chain(monkeypatch, tmp_path):
    _cache(tmp_path)
    calls = []
    apis = []
    class Api:
        def __init__(self, i):
            self._chan_tdx_endpoint = (f"host-{i}", 7709)
            self.disconnected = False
        def get_security_bars(self, **kwargs):
            return [{"datetime": "2026-10-09 13:00", "open": 10, "high": 11, "low": 9, "close": 10, "vol": 1}]
        def disconnect(self):
            self.disconnected = True
    def connect(**kwargs):
        calls.append(kwargs)
        api = Api(len(calls))
        apis.append(api)
        return api
    monkeypatch.setattr(data_sources, "_connect_tdx_hq", connect)
    monkeypatch.setattr(data_sources, "_load_pytdx_hq", lambda: (None,
        SimpleNamespace(KLINE_TYPE_5MIN=0), [(str(i), f"host-{i}", 7709) for i in range(1,4)]))
    monkeypatch.setattr(data_sources.time, "sleep", lambda _: None)
    monkeypatch.setattr(data_sources, "_TDX_REJECTED_RESPONSE_ROOT", tmp_path / "rejected")
    bao_calls = _mock_bao(monkeypatch, tmp_path, _bao_response(), calls)
    analyzed = []
    def analyze(**kwargs):
        analyzed.append(kwargs)
        assert all(row["close"] == 20 and row["volume"] == 10000 for row in kwargs["klines"])
        return {"event_bundle": {}, "l0_signal_bundle": {}, "official_engine": "existing_v33",
            "bsp_rules_revision": "unchanged", "level_counts": {}, "contract_validation": {"passed": True},
            "prospective_tail_diagnostics": {}, "signal_status": "ok", "signal_failures": {}, "coverage": {}}
    monkeypatch.setattr(scanner, "analyze_official_snapshot", analyze)
    result = scanner.scan_symbol(stock={"symbol": "sh.600004"}, config=_config(tmp_path))
    assert result["ok"] is True and len(analyzed) == 1
    assert result["data_provenance"]["provider"] == "baostock"
    assert len(bao_calls) == 1 and bao_calls[0]["start_dt"] == START
    assert all(api.disconnected for api in apis)
    stored = kline_cache.load_cached_klines(tmp_path / "cache", "sh.600004")
    assert stored.provenance["provider"] == "baostock" and all(row["close"] == 20 for row in stored)


@pytest.mark.parametrize("bad_kind,expected_class", [
    ("stale", "transient"),
    ("adjusted", "deterministic"),
    ("duplicate", "deterministic"),
    ("1300", "deterministic"),
    ("short", "deterministic"),
])
def test_bad_baostock_batch_preserves_old_cache_and_is_terminal(
    monkeypatch, tmp_path, bad_kind, expected_class
):
    cache = _cache(tmp_path)
    before = cache.read_bytes()
    monkeypatch.setattr(kline_cache, "fetch_klines_from_source", lambda **_: (_ for _ in ()).throw(data_sources.TdxNoDataError("exhausted")))
    response = _bao_response()
    if bad_kind == "stale":
        response["raw_rows"] = [row for row in response["raw_rows"] if row[0] != "2026-10-09"]
    elif bad_kind == "adjusted":
        response["response_adjustflag"] = "2"
    elif bad_kind == "duplicate":
        response["raw_rows"].insert(1, response["raw_rows"][0])
    elif bad_kind == "1300":
        response["raw_rows"][0][1] = "20260831130000000"
    else:
        response["raw_rows"] = response["raw_rows"][-48:]
    calls = _mock_bao(monkeypatch, tmp_path, response)
    result = scanner.scan_symbol(stock={"symbol": "sh.600004"}, config=_config(tmp_path))
    assert result["ok"] is False and result["failure_class"] == expected_class
    assert cache.read_bytes() == before and len(calls) == 1
    context = result["official_failure_diagnostics"]["failure_context"]
    assert context["fallback_failure_context"]["evidence_path"].endswith("baostock_raw.json")


@pytest.mark.parametrize("fallback_source", ["baostock", ""])
def test_return_from_baostock_cache_to_tdx_replaces_whole_range(monkeypatch, tmp_path, fallback_source):
    _cache(tmp_path, "baostock")
    requests = []
    def source(**kwargs):
        requests.append(kwargs)
        return [row for row in _primary_rows() if kline_cache.parse_datetime(row["time"]) >= kwargs["start_dt"]]
    monkeypatch.setattr(kline_cache, "fetch_klines_from_source", source)
    config = dict(_config(tmp_path), fallback_data_source=fallback_source)
    for _ in range(2):
        rows = scanner._load_rows(symbol="sh.600004", config=config,
            start_dt=START, end_dt_exclusive=END, fetcher=None)
        assert rows.provenance["provider"] == "tdx" and all(row["close"] == 30 for row in rows)
    assert requests[0]["start_dt"] == START and requests[1]["start_dt"] > START


def test_protocol_failure_does_not_start_independent_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(kline_cache, "fetch_klines_from_source", lambda **_: (_ for _ in ()).throw(
        data_sources.TdxProviderDataError("invalid numeric contract")))
    monkeypatch.setattr(baostock_fallback, "fetch_baostock_response", lambda **_: pytest.fail("unexhausted protocol error used fallback"))
    with pytest.raises(data_sources.TdxProviderDataError):
        kline_cache.fetch_symbol_klines(symbol="sh.600004", start_dt=START, end_dt_exclusive=END,
                                      fallback_data_source="baostock")


@pytest.mark.parametrize("failure", ["unknown", "timeout", "empty"])
@pytest.mark.parametrize("boundary", ["scanner", "cache"])
def test_source_replacement_failure_never_uses_stale_baostock_cache(monkeypatch, tmp_path, failure, boundary):
    cache = _cache(tmp_path, "baostock")
    before = cache.read_bytes()
    def fetch(**_):
        if failure == "unknown":
            raise RuntimeError("provider parse failure")
        if failure == "timeout":
            raise TimeoutError("provider timeout")
        return []
    monkeypatch.setattr(scanner if boundary == "scanner" else kline_cache, "fetch_symbol_klines", fetch)
    config = dict(_config(tmp_path), fallback_data_source="", strict_production_gate=False)
    with pytest.raises((RuntimeError, TimeoutError, kline_cache.KlineValidationError, scanner.TransientFetchError, scanner.OfficialAnalysisError)):
        if boundary == "scanner":
            scanner._load_rows(symbol="sh.600004", config=config,
                start_dt=START, end_dt_exclusive=END, fetcher=None)
        else:
            kline_cache.load_or_fetch_symbol_klines(symbol="sh.600004", cache_root=tmp_path / "cache",
                start_dt=START, end_dt_exclusive=END, fallback_data_source="")
    assert cache.read_bytes() == before


def test_baostock_timeout_is_one_bounded_request_with_receipt(monkeypatch, tmp_path):
    monkeypatch.setattr(baostock_fallback, "_RESPONSE_ROOT", tmp_path)
    calls = []
    def timed_out(command, **kwargs):
        calls.append((command, kwargs))
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])
    monkeypatch.setattr(baostock_fallback.subprocess, "run", timed_out)
    response, path = baostock_fallback.fetch_baostock_response(
        symbol="sh.600004", start_dt=START, end_dt_exclusive=END, timeout_seconds=999)
    assert len(calls) == 1 and calls[0][1]["timeout"] == 60
    assert response["status"] == "FAILED" and "timeout" in response["error"]
    assert response["request"]["adjustflag"] == "3"
    assert json.loads(path.read_text(encoding="utf-8")) == response


def test_short_source_replacement_cannot_restore_old_baostock_cache(monkeypatch, tmp_path):
    cache = _cache(tmp_path, "baostock")
    before = cache.read_bytes()
    short = kline_cache.KlineBatch(_primary_rows()[-48:], {"provider": "tdx"})
    monkeypatch.setattr(kline_cache, "fetch_symbol_klines", lambda **_: short)
    with pytest.raises(kline_cache.KlineValidationError, match="source_replacement_below_minimum_rows"):
        kline_cache.load_or_fetch_symbol_klines(symbol="sh.600004", cache_root=tmp_path / "cache",
            start_dt=START, end_dt_exclusive=END, min_rows_for_cache=800)
    assert cache.read_bytes() == before


def test_worker_uses_returned_adjustment_column_without_batch_attribute(monkeypatch):
    import baostock as bs
    fixture = _bao_response()
    class Query:
        fields = fixture["fields"]
        error_code = "0"
        index = -1
        def next(self):
            self.index += 1
            return self.index < 2
        def get_row_data(self):
            return fixture["raw_rows"][self.index]
    monkeypatch.setattr(bs, "login", lambda: SimpleNamespace(error_code="0"))
    monkeypatch.setattr(bs, "logout", lambda: None)
    monkeypatch.setattr(bs, "query_history_k_data_plus", lambda **_: Query())
    result = baostock_fallback._request_rows({"symbol": "sh.600004", "start_date": "2026-08-31", "end_date": "2026-10-09"})
    assert result["status"] == "SUCCEEDED" and result["response_adjustflag"] == "3"
    assert len(result["raw_rows"]) == 2


def test_primary_invalid_and_baostock_recv_error_retries_to_scan_limit_without_cache_write(
    monkeypatch, tmp_path
):
    cache = _cache(tmp_path)
    before = cache.read_bytes()
    monkeypatch.setattr(
        kline_cache, "fetch_klines_from_source", _exhausted_invalid_primary
    )
    response = {
        "status": "FAILED",
        "error": "_BaoStockProviderError: baostock_login:10002007:网络接收错误。",
        "error_stage": "login",
        "error_code": "10002007",
        "error_message": "网络接收错误。",
        "raw_rows": [],
    }
    calls = _mock_bao(monkeypatch, tmp_path, response)

    result = scanner._scan_one_with_retry(
        stock={"symbol": "sh.600004"},
        config=dict(_config(tmp_path), scan_max_attempts=3),
        fetcher=None,
        progress_callback=None,
    )

    assert len(calls) == 3
    assert result["scan_attempts"] == 3
    assert result["failure_code"] == "baostock_transport"
    assert result["failure_class"] == "transient"
    assert all(
        item["failure_class"] == "transient"
        for item in result["attempt_history"]
    )
    context = result["official_failure_diagnostics"]["failure_context"]
    assert "13:00" in context["primary_error"]
    assert context["fallback_failure_context"]["fallback_error_code"] == "10002007"
    assert cache.read_bytes() == before


def test_malformed_baostock_rows_remain_deterministic_and_are_not_retried(
    monkeypatch, tmp_path
):
    cache = _cache(tmp_path)
    before = cache.read_bytes()
    monkeypatch.setattr(
        kline_cache, "fetch_klines_from_source", _exhausted_invalid_primary
    )
    response = _bao_response()
    response["raw_rows"][0] = response["raw_rows"][0][:-1]
    calls = _mock_bao(monkeypatch, tmp_path, response)

    result = scanner._scan_one_with_retry(
        stock={"symbol": "sh.600004"},
        config=dict(_config(tmp_path), scan_max_attempts=3),
        fetcher=None,
        progress_callback=None,
    )

    assert len(calls) == 1
    assert result["scan_attempts"] == 1
    assert result["failure_code"] == "invalid_kline"
    assert result["failure_class"] == "deterministic"
    assert cache.read_bytes() == before
