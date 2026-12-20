from __future__ import annotations

import sys
import json
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from _paths import add_project_paths  # noqa: E402

add_project_paths()

from chan_recursive_engine.a_share import kline_cache  # noqa: E402
from chan_recursive_engine.io import data_sources  # noqa: E402
from chan_recursive_engine.io.data_sources import TdxTransportError  # noqa: E402


class _Params:
    KLINE_TYPE_1MIN = 8
    KLINE_TYPE_5MIN = 0
    KLINE_TYPE_15MIN = 1
    KLINE_TYPE_30MIN = 2
    KLINE_TYPE_1HOUR = 3
    KLINE_TYPE_DAILY = 9


class _FakeApi:
    def __init__(self, pages):
        self._pages = list(pages)
        self.disconnected = False

    def get_security_bars(self, **kwargs):
        if not self._pages:
            return []
        return self._pages.pop(0)

    def disconnect(self):
        self.disconnected = True


def _valid_bars() -> list[dict]:
    return [
        {
            "datetime": "2026-07-30 14:55",
            "open": 10.0,
            "high": 10.2,
            "low": 9.9,
            "close": 10.1,
            "vol": 100,
        },
        {
            "datetime": "2026-07-30 15:00",
            "open": 10.1,
            "high": 10.3,
            "low": 10.0,
            "close": 10.2,
            "vol": 120,
        },
    ]


@pytest.mark.parametrize("recover", [True, False])
def test_1300_batch_rotation_preserves_raw_response_and_failed_cache(monkeypatch, tmp_path, recover):
    # The first batch contains duplicate 13:00 records and a legal row whose
    # price differs from the replacement. None may leak into the good batch.
    bad = _valid_bars()
    bad[0]["datetime"] = "2026-07-30 13:00"
    bad[0].update(year=2026, month=7, day=30, hour=13, minute=0)
    bad.insert(1, dict(bad[0]))
    bad[-1].update(open=90, high=92, low=89, close=91)
    # The fixture cache below has no provider binding. A replacement batch
    # must cover its earlier close as well as the new trading day.
    replacement = [dict(_valid_bars()[0], datetime="2026-07-29 15:00", close=10.0), *_valid_bars()]
    batches = [bad, replacement] if recover else [bad, bad, bad]
    apis = [_FakeApi([batch]) for batch in batches]
    endpoints = [(f"host-{i}", 7709) for i in range(len(apis))]
    for api, endpoint in zip(apis, endpoints):
        api._chan_tdx_endpoint = endpoint
    connections = []
    monkeypatch.setattr(data_sources, "_load_pytdx_hq", lambda: (
        object, _Params, [(host, host, port) for host, port in endpoints]))
    monkeypatch.setattr(data_sources.time, "sleep", lambda _: None)
    monkeypatch.setattr(data_sources, "_TDX_REJECTED_RESPONSE_ROOT", tmp_path / "rejected", raising=False)
    monkeypatch.setattr(data_sources, "_tdx_hq_mark_unhealthy", lambda _: pytest.fail("symbol error poisoned host health"))

    def connect(**kwargs):
        i = len(connections)
        assert set(kwargs["exclude_endpoints"]) == set(endpoints[:i])
        connections.append(kwargs)
        return apis[i]

    monkeypatch.setattr(data_sources, "_connect_tdx_hq", connect)
    cache = kline_cache.write_cached_klines(tmp_path / "cache", "sh.600009", [{
        "time": "2026-07-29 15:00:00", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 10}])
    before = cache.read_bytes()
    def fetch():
        return kline_cache.load_or_fetch_symbol_klines(
            symbol="sh.600009", cache_root=tmp_path / "cache", refresh=True,
            start_dt=datetime(2026, 7, 1), end_dt_exclusive=datetime(2026, 7, 31),
            max_retry=99, max_bars=800, min_rows_for_cache=1)

    if recover:
        rows = fetch()
        assert rows[0]["time"] == "2026-07-29 15:00:00"
        assert rows[-1]["close"] == 10.2
        assert all("13:00" not in row["time"] and row["close"] < 90 for row in rows)
    else:
        with pytest.raises(kline_cache.KlineValidationError, match="13:00:00") as failure:
            fetch()
        context = failure.value.failure_context["endpoint_recovery"]
        assert context["attempt_limit"] == 3 and context["exhausted"] is True
        assert len(context["rejected_responses"]) == 3
        assert cache.read_bytes() == before
        from a_share_scanner.scanner import _exception_failure_code
        assert _exception_failure_code(failure.value) == ("invalid_kline", "deterministic")
    assert len(connections) == (2 if recover else 3)
    assert all(api.disconnected for api in apis)
    saved = sorted((tmp_path / "rejected").rglob("*.json"))
    assert len(saved) == (1 if recover else 3)
    payload = json.loads(saved[0].read_text(encoding="utf-8"))
    assert payload["raw_pages"][0]["rows"] == bad
    assert payload["raw_sha256"] == data_sources._tdx_evidence_sha(bad)
    assert payload["endpoint"] == "host-0:7709"
    assert payload["range"] == {"start_dt": "2026-07-01T00:00:00", "end_dt_exclusive": "2026-07-31T00:00:00"}
    assert payload["attempt"] == 1 and payload["attempt_limit"] == 3
    assert payload["failure_context"]["provider_time_evidence"]["raw_timestamp_occurrences"] == 2
    assert not list((tmp_path / "rejected").rglob("*.tmp"))


@pytest.mark.parametrize("failure_kind", ["other_time", "ohlc", "save_error"])
def test_1300_recovery_does_not_retry_other_validation_or_unsaved_response(monkeypatch, tmp_path, failure_kind):
    bars = _valid_bars()
    if failure_kind == "ohlc":
        bars[0]["high"] = 1
    else:
        bars[0]["datetime"] = "2026-07-30 13:00" if failure_kind == "save_error" else "2026-07-30 12:00"
    api = _FakeApi([bars])
    api._chan_tdx_endpoint = ("bad-host", 7709)
    calls = []
    monkeypatch.setattr(data_sources, "_load_pytdx_hq", lambda: (object, _Params, [("bad", "bad-host", 7709)]))
    monkeypatch.setattr(data_sources, "_connect_tdx_hq", lambda **kwargs: calls.append(kwargs) or api)
    monkeypatch.setattr(data_sources, "_TDX_REJECTED_RESPONSE_ROOT", tmp_path / "rejected", raising=False)
    if failure_kind == "save_error":
        def cannot_save(**kwargs):
            raise OSError("disk unavailable")
        monkeypatch.setattr(data_sources, "_persist_tdx_rejected_response", cannot_save, raising=False)
    with pytest.raises(kline_cache.KlineValidationError) as failure:
        kline_cache.fetch_symbol_klines(symbol="sh.600009", start_dt=datetime(2026, 7, 1),
                                       end_dt_exclusive=datetime(2026, 7, 31), max_retry=3)
    assert len(calls) == 1 and api.disconnected
    if failure_kind == "save_error":
        assert "disk unavailable" in failure.value.failure_context["evidence_save_error"]
    assert not list((tmp_path / "rejected").rglob("*.json"))


def test_1300_recovery_short_batch_does_not_restart_retry_budget(monkeypatch, tmp_path):
    bad = _valid_bars()
    bad[0]["datetime"] = "2026-07-30 13:00"
    apis = [_FakeApi([bad]), _FakeApi([_valid_bars()])]
    for i, api in enumerate(apis):
        api._chan_tdx_endpoint = (f"host-{i}", 7709)
    calls = []
    monkeypatch.setattr(data_sources, "_load_pytdx_hq", lambda: (
        object, _Params, [(f"host-{i}", f"host-{i}", 7709) for i in range(2)]))
    monkeypatch.setattr(data_sources.time, "sleep", lambda _: None)
    monkeypatch.setattr(data_sources, "_TDX_REJECTED_RESPONSE_ROOT", tmp_path / "rejected")

    def connect(**kwargs):
        i = len(calls)
        calls.append(kwargs)
        assert i < 2, "short batch restarted the TDX retry budget"
        return apis[i]

    monkeypatch.setattr(data_sources, "_connect_tdx_hq", connect)
    from a_share_scanner.scanner import scan_symbol
    result = scan_symbol(stock={"symbol": "sh.600009"}, config={
        "cache_root": str(tmp_path / "cache"), "end_date": "2026-07-30",
        "refresh": True, "max_retry": 3, "min_kline_count": 800, "max_bars": 800})
    assert result["ok"] is False and result["reason"] == "kline_count_below_800: 2"
    assert len(calls) == 2 and all(api.disconnected for api in apis)
    assert len(list((tmp_path / "rejected").rglob("*.json"))) == 1


def test_tdx_empty_first_page_rotates_and_retries(
    monkeypatch,
) -> None:
    apis = [_FakeApi([[]]), _FakeApi([_valid_bars()])]
    starts: list[int] = []

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (
            object,
            _Params,
            [
                ("fixture-a", "127.0.0.1", 7709),
                ("fixture-b", "127.0.0.2", 7709),
                ("fixture-c", "127.0.0.3", 7709),
            ],
        ),
    )

    def fake_connect(max_retry, *, start_index=0):
        starts.append(start_index)
        return apis[len(starts) - 1]

    monkeypatch.setattr(data_sources, "_connect_tdx_hq", fake_connect)

    rows = data_sources.fetch_tdx_klines(
        symbol="sh.600009",
        base_level="5M",
        start_dt=datetime(2026, 7, 1),
        end_dt_exclusive=datetime(2026, 7, 31),
        market="cn",
        max_retry=2,
        max_bars=800,
    )

    assert len(rows) == 2
    assert rows[-1]["time"] == "2026-07-30 15:00:00"
    assert len(starts) == 2
    assert starts[0] != starts[1]
    assert all(api.disconnected for api in apis)


def test_tdx_evidence_sink_is_per_call_and_reaches_symbol_fetch(monkeypatch) -> None:
    api = _FakeApi([_valid_bars()])
    api._chan_tdx_endpoint = ("fixture-host", 7709)
    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (object, _Params, [("fixture", "fixture-host", 7709)]),
    )
    monkeypatch.setattr(data_sources, "_connect_tdx_hq", lambda **kwargs: api)
    events: list[dict] = []
    rows = data_sources.fetch_tdx_klines(
        symbol="sh.600009",
        base_level="5M",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 31),
        market="cn",
        max_retry=1,
        max_bars=800,
        evidence_sink=events.append,
    )
    assert len(rows) == 2
    assert events
    assert all(event["symbol"] == "sh.600009" for event in events)
    assert all(event["endpoint"] == "fixture-host:7709" for event in events)
    assert all("raw_sha256" in event and "normalized_sha256" in event for event in events)
    assert all("range" in event and "attempt" in event and "page" in event for event in events)
    assert any(event["page"] == "normalized" and event["count"] == 2 for event in events)

    forwarded: list[dict] = []
    captured: dict[str, object] = {}

    def source(**kwargs):
        captured["evidence_sink"] = kwargs.get("evidence_sink")
        kwargs["evidence_sink"]({"symbol": kwargs["symbol"], "endpoint": "diagnostic:test"})
        return _valid_bars()

    monkeypatch.setattr(kline_cache, "fetch_klines_from_source", source)
    fetched = kline_cache.fetch_symbol_klines(
        symbol="sh.600009",
        base_level="5M",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 31),
        evidence_sink=forwarded.append,
    )
    assert len(fetched) == 2
    assert callable(captured["evidence_sink"])
    assert forwarded == [{"symbol": "sh.600009", "endpoint": "diagnostic:test"}]


def test_tdx_all_empty_hosts_raise_instead_of_returning_empty(
    monkeypatch,
) -> None:
    calls = 0

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (object, _Params, [("fixture", "127.0.0.1", 7709)]),
    )

    def fake_connect(max_retry, *, start_index=0):
        nonlocal calls
        calls += 1
        return _FakeApi([[]])

    monkeypatch.setattr(data_sources, "_connect_tdx_hq", fake_connect)

    with pytest.raises(RuntimeError, match="tdx_empty_first_page"):
        data_sources.fetch_tdx_klines(
            symbol="sh.600009",
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 7, 31),
            market="cn",
            max_retry=3,
            max_bars=800,
        )

    assert calls == 3


def test_tdx_connection_can_start_from_a_rotated_host(
    monkeypatch,
) -> None:
    connected: list[str] = []

    class FakeConnectApi:
        def __init__(self, **kwargs):
            pass

        def connect(self, host, port, time_out):
            connected.append(host)
            return True

        def get_security_bars(self, **kwargs):
            return _valid_bars()

        def disconnect(self):
            pass

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (
            FakeConnectApi,
            _Params,
            [
                ("a", "host-a", 7709),
                ("b", "host-b", 7709),
                ("c", "host-c", 7709),
            ],
        ),
    )

    api = data_sources._connect_tdx_hq(max_retry=1, start_index=1)
    api.disconnect()

    assert connected == ["host-b"]


def test_tdx_connect_runtime_error_is_wrapped_as_typed_transport(
    monkeypatch,
) -> None:
    class FailingConnectApi:
        def __init__(self, **kwargs):
            pass

        def connect(self, host, port, time_out):
            raise OSError("socket reset by peer")

        def disconnect(self):
            pass

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (
            FailingConnectApi,
            _Params,
            [("fixture", "host-a", 7709)],
        ),
    )

    with pytest.raises(TdxTransportError, match="tdx_hq_connect_failed") as raised:
        data_sources._connect_tdx_hq(max_retry=1)
    assert isinstance(raised.value.__cause__, OSError)


def test_tdx_hq_quarantine_persists_across_fetch_calls(
    monkeypatch,
) -> None:
    hosts = [
        ("fixture-a", "quarantine-a", 7709),
        ("fixture-b", "quarantine-b", 7709),
        ("fixture-c", "quarantine-c", 7709),
    ]
    connected: list[str] = []

    class FailingConnectApi:
        def __init__(self, **kwargs):
            pass

        def connect(self, host, port, time_out):
            connected.append(host)
            return False

        def disconnect(self):
            pass

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (FailingConnectApi, _Params, hosts),
    )
    data_sources._TDX_HQ_HEALTHY_UNTIL.clear()
    data_sources._TDX_HQ_QUARANTINED_UNTIL.clear()
    try:
        with pytest.raises(TdxTransportError, match="tdx_hq_connect_failed"):
            data_sources._connect_tdx_hq(max_retry=1)
        assert set(connected) == {item[1] for item in hosts}

        # Health state is process-wide: a subsequent symbol/fetch must not
        # silently retry the quarantined endpoints or downgrade the failure
        # to an ordinary RuntimeError.
        with pytest.raises(
            TdxTransportError,
            match="tdx_hq_all_endpoints_quarantined_for_fetch",
        ):
            data_sources._connect_tdx_hq(max_retry=3)
        assert len(connected) == len(hosts)
    finally:
        data_sources._TDX_HQ_HEALTHY_UNTIL.clear()
        data_sources._TDX_HQ_QUARANTINED_UNTIL.clear()


def test_tdx_hq_runtime_protocol_error_is_not_reclassified(
    monkeypatch,
) -> None:
    class MalformedConnectApi:
        def __init__(self, **kwargs):
            pass

        def connect(self, host, port, time_out):
            raise RuntimeError("tdx schema malformed during connect")

        def disconnect(self):
            pass

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (MalformedConnectApi, _Params, [("fixture", "protocol-host", 7709)]),
    )
    with pytest.raises(RuntimeError, match="schema malformed") as raised:
        data_sources._connect_tdx_hq(max_retry=1)
    assert not isinstance(raised.value, TdxTransportError)


def test_tdx_probe_only_wraps_explicit_transport_and_propagates_schema(
    monkeypatch,
) -> None:
    class ProbeApi:
        def __init__(self, exc):
            self.exc = exc

        def get_security_bars(self, **kwargs):
            raise self.exc

    with pytest.raises(TdxTransportError, match="probe_transport"):
        data_sources._tdx_hq_probe(ProbeApi(TimeoutError("probe timeout")), _Params)
    with pytest.raises(RuntimeError, match="probe schema malformed"):
        data_sources._tdx_hq_probe(
            ProbeApi(RuntimeError("probe schema malformed")),
            _Params,
        )


def test_tdx_ex_runtime_protocol_error_is_not_reclassified_and_oserror_is(
    monkeypatch,
) -> None:
    class ExApi:
        exc: BaseException | None = None

        def __init__(self, **kwargs):
            pass

        def connect(self, host, port, time_out):
            if self.exc is not None:
                raise self.exc
            return False

        def disconnect(self):
            pass

    monkeypatch.setattr(data_sources, "_load_pytdx_exhq", lambda: (ExApi, _Params))
    ExApi.exc = RuntimeError("tdx ex protocol malformed")
    with pytest.raises(RuntimeError, match="ex protocol malformed") as protocol:
        data_sources._connect_tdx_ex(max_retry=1)
    assert not isinstance(protocol.value, TdxTransportError)

    ExApi.exc = OSError("ex socket reset")
    with pytest.raises(TdxTransportError, match="tdx_ex_connect_failed"):
        data_sources._connect_tdx_ex(max_retry=1)


def test_tdx_fetch_wraps_explicit_transport_but_not_protocol_runtime_error(
    monkeypatch,
) -> None:
    calls = 0

    def failing_connect(**kwargs):
        nonlocal calls
        calls += 1
        raise TimeoutError("socket timeout")

    monkeypatch.setattr(data_sources, "_connect_tdx_hq", failing_connect)
    with pytest.raises(TdxTransportError, match="tdx_transport"):
        data_sources.fetch_tdx_klines(
            symbol="sh.600009",
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 7, 31),
            market="cn",
            max_retry=2,
            max_bars=800,
        )
    assert calls == 2

    class ProtocolApi(_FakeApi):
        def get_security_bars(self, **kwargs):
            raise RuntimeError("tdx protocol malformed payload")

    monkeypatch.setattr(
        data_sources,
        "_connect_tdx_hq",
        lambda **kwargs: ProtocolApi([]),
    )
    with pytest.raises(RuntimeError, match="protocol malformed") as protocol:
        data_sources.fetch_tdx_klines(
            symbol="sh.600009",
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 7, 31),
            market="cn",
            max_retry=1,
            max_bars=800,
        )
    assert not isinstance(protocol.value, TdxTransportError)


def test_tdx_connection_skips_socket_only_host_with_empty_probe(
    monkeypatch,
) -> None:
    connected: list[str] = []

    class FakeConnectApi:
        def __init__(self, **kwargs):
            self.host = ""

        def connect(self, host, port, time_out):
            self.host = host
            connected.append(host)
            return True

        def get_security_bars(self, **kwargs):
            return [] if self.host == "empty-host" else _valid_bars()

        def disconnect(self):
            pass

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (
            FakeConnectApi,
            _Params,
            [
                ("empty", "empty-host", 7709),
                ("valid", "valid-host", 7709),
            ],
        ),
    )

    api = data_sources._connect_tdx_hq(max_retry=1)
    endpoint = data_sources._tdx_hq_endpoint(api)
    api.disconnect()

    assert connected == ["empty-host", "valid-host"]
    assert endpoint == ("valid-host", 7709)


def test_tdx_host_offset_is_stateless_and_spreads_symbols() -> None:
    symbols = [f"sh.{600000 + index:06d}" for index in range(20)]

    first_attempts = {
        data_sources._tdx_hq_start_index(
            symbol=symbol,
            attempt=1,
            host_count=11,
        )
        for symbol in symbols
    }
    retry_offsets = [
        data_sources._tdx_hq_start_index(
            symbol="sh.600009",
            attempt=attempt,
            host_count=11,
        )
        for attempt in range(1, 4)
    ]

    assert len(first_attempts) > 1
    assert len(set(retry_offsets)) == 3


def test_tdx_symbol_empty_or_range_errors_do_not_quarantine_host() -> None:
    assert data_sources._tdx_error_is_transport_failure(
        RuntimeError("tdx_empty_first_page: symbol=sh.600009")
    ) is False
    assert data_sources._tdx_error_is_transport_failure(
        RuntimeError("tdx_no_rows_in_requested_range: symbol=sh.600009")
    ) is False
    assert data_sources._tdx_error_is_transport_failure(
        RuntimeError("tdx_hq_probe_empty: host=fixture:7709")
    ) is False
    assert data_sources._tdx_error_is_transport_failure(
        TimeoutError("socket timeout")
    ) is True
    assert data_sources._tdx_error_is_transport_failure(
        RuntimeError("tdx protocol malformed payload")
    ) is False


def test_empty_refresh_does_not_create_an_empty_cache(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(
        kline_cache,
        "fetch_symbol_klines",
        lambda **kwargs: [],
    )
    path = kline_cache.cache_path_for_symbol(
        tmp_path,
        "sh.600009",
        "5M",
    )

    with pytest.raises(RuntimeError, match="no_kline_rows_fetched"):
        kline_cache.load_or_fetch_symbol_klines(
            symbol="sh.600009",
            cache_root=tmp_path,
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 7, 31),
            refresh=True,
            min_rows_for_cache=800,
        )

    assert not path.exists()
