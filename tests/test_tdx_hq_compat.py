from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from _paths import add_project_paths  # noqa: E402

add_project_paths()

from pytdx.errors import TdxFunctionCallError  # noqa: E402

from chan_recursive_engine.io import data_sources  # noqa: E402
from chan_recursive_engine.io.tdx_hq_compat import (  # noqa: E402
    TdxHqMacCompatAPI,
    TdxMacProtocolError,
    TdxSecurityListProtocolError,
    _CompatGetSecurityList,
    _MacSecurityBarsCmd,
)


def _command(
    *,
    category: int = 0,
    market: int = 1,
    code: str = "600000",
    start: int = 0,
    count: int = 1,
) -> _MacSecurityBarsCmd:
    command = _MacSecurityBarsCmd(None)
    command.setParams(category, market, code, start, count)
    return command


def _payload(
    *,
    market: int = 1,
    code: str = "600000",
    category: int = 0,
    start: int = 0,
    rows: list[tuple] | None = None,
    trailer: bytes = b"",
) -> bytes:
    bars = rows if rows is not None else [
        (20261027, 10 * 3600, 10.1234, 10.3, 10.0, 10.2, 12345.0, 678.0, 900.0)
    ]
    header = struct.pack(
        "<H22sHBHI",
        market,
        code.encode("ascii"),
        category,
        1,
        len(bars),
        start,
    )
    return header + b"".join(struct.pack("<II7f", *bar) for bar in bars) + trailer


def _wrapped(exc: BaseException) -> TdxFunctionCallError:
    wrapped = TdxFunctionCallError("calling function error")
    wrapped.original_exception = exc
    return wrapped


def test_mac_request_uses_unadjusted_one_minute_period() -> None:
    command = _command(category=8)
    frame_head, customize, version, zipped, unzipped = struct.unpack_from(
        "<BIBHH", command.send_pkg, 0
    )
    message_id = struct.unpack_from("<H", command.send_pkg, 10)[0]
    request = struct.unpack_from("<H22sHHIHHbbbbH4s", command.send_pkg, 12)

    assert (frame_head, customize, version) == (0x1C, 0, 1)
    assert zipped == unzipped == len(command.send_pkg) - 10
    assert message_id == 0x122E
    assert request[2] == 7
    assert request[6] == 0


def test_mac_response_parses_bars_and_ignores_metadata_trailer() -> None:
    command = _command(count=2)
    response = _payload(
        rows=[
            (20261027, 9 * 3600 + 35 * 60, 10.1234, 10.3, 10.0, 10.2, 12345.0, 678.0, 900.0),
            (20261027, 9 * 3600 + 40 * 60, 10.2234, 10.4, 10.1, 10.3, 22345.0, 778.0, 1000.0),
        ],
        trailer=bytes(range(120)),
    )

    rows = command.parseResponse(response)

    assert len(rows) == 2
    assert rows[0] == {
        "open": 10.123,
        "high": 10.3,
        "low": 10.0,
        "close": 10.2,
        "vol": 678.0,
        "amount": 12345.0,
        "datetime": "2026-10-27 09:35",
        "year": 2026,
        "month": 10,
        "day": 27,
        "hour": 9,
        "minute": 35,
    }
    assert rows[1]["datetime"] == "2026-10-27 09:40"


def test_mac_daily_bar_preserves_pytdx_close_time() -> None:
    command = _command(category=9)
    response = _payload(
        category=4,
        rows=[(20261027, 0, 10.0, 10.3, 9.9, 10.2, 1.0, 2.0, 3.0)],
    )

    assert command.parseResponse(response)[0]["datetime"] == "2026-10-27 15:00"


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (_payload()[:-1], "truncated_body"),
        (_payload(market=0), "identity_mismatch"),
        (
            _payload(rows=[(20260230, 0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)]),
            "invalid_bar_datetime",
        ),
        (
            _payload(rows=[(20261027, 0, math.nan, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)]),
            "non_finite_bar",
        ),
        (
            _payload(rows=[(20261027, 9 * 3600 + 35 * 60 + 1, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)]),
            "invalid_seconds",
        ),
    ],
)
def test_mac_response_rejects_truncation_identity_date_and_nonfinite(
    response: bytes,
    message: str,
) -> None:
    with pytest.raises(TdxMacProtocolError, match=message):
        _command().parseResponse(response)


def test_mac_api_splits_800_into_700_and_100_in_old_to_new_order(
    monkeypatch,
) -> None:
    calls: list[tuple[int, int]] = []

    def fake_call(command):
        calls.append((command.start, command.count))
        if command.start == 0:
            return [{"sequence": value} for value in range(100, 800)]
        if command.start == 700:
            return [{"sequence": value} for value in range(0, 100)]
        raise AssertionError(command.start)

    monkeypatch.setattr(_MacSecurityBarsCmd, "call_api", fake_call)
    api = TdxHqMacCompatAPI(raise_exception=True, auto_retry=False)

    rows = api.get_security_bars(0, 1, "600000", 0, 800)

    assert calls == [(0, 700), (700, 100)]
    assert [row["sequence"] for row in rows] == list(range(800))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"count": -1},
        {"count": 801},
        {"start": -1},
        {"category": 12},
        {"market": 2},
        {"code": "60000A"},
    ],
)
def test_mac_api_rejects_invalid_parameters(kwargs: dict) -> None:
    values = {"category": 0, "market": 1, "code": "600000", "start": 0, "count": 1}
    values.update(kwargs)
    api = TdxHqMacCompatAPI(raise_exception=True, auto_retry=False)

    with pytest.raises(TdxFunctionCallError) as raised:
        api.get_security_bars(**values)
    assert isinstance(raised.value.original_exception, ValueError)


def test_mac_api_zero_count_does_not_send(monkeypatch) -> None:
    monkeypatch.setattr(
        _MacSecurityBarsCmd,
        "call_api",
        lambda command: pytest.fail("zero count must not send a request"),
    )
    api = TdxHqMacCompatAPI(raise_exception=True, auto_retry=False)

    assert api.get_index_bars(0, 1, "000001", 0, 0) == []


def test_wrapped_socket_is_transport_but_wrapped_schema_is_not() -> None:
    assert data_sources._is_explicit_tdx_transport_exception(
        _wrapped(OSError("socket reset"))
    )
    assert not data_sources._is_explicit_tdx_transport_exception(
        _wrapped(ValueError("schema mismatch"))
    )
    assert not data_sources._is_explicit_tdx_transport_exception(
        _wrapped(struct.error("malformed struct"))
    )
    assert not data_sources._is_explicit_tdx_transport_exception(
        _wrapped(RuntimeError("protocol runtime"))
    )
    unrelated = RuntimeError("provider wrapper")
    unrelated.original_exception = OSError("must not be unwrapped")
    assert not data_sources._is_explicit_tdx_transport_exception(unrelated)


def test_tdx_hq_factory_enables_exceptions(monkeypatch) -> None:
    constructor_kwargs: list[dict] = []

    class FakeApi:
        def __init__(self, **kwargs):
            constructor_kwargs.append(kwargs)

        def connect(self, host, port, time_out):
            return True

        def get_security_bars(self, **kwargs):
            return [{"datetime": "2026-10-27 09:35"}]

        def disconnect(self):
            pass

    class Params:
        KLINE_TYPE_5MIN = 0

    monkeypatch.setattr(
        data_sources,
        "_load_pytdx_hq",
        lambda: (FakeApi, Params, [("fixture", "127.0.0.1", 7709)]),
    )
    data_sources._TDX_HQ_HEALTHY_UNTIL.clear()
    data_sources._TDX_HQ_QUARANTINED_UNTIL.clear()
    try:
        api = data_sources._connect_tdx_hq(max_retry=1)
        api.disconnect()
    finally:
        data_sources._TDX_HQ_HEALTHY_UNTIL.clear()
        data_sources._TDX_HQ_QUARANTINED_UNTIL.clear()

    assert constructor_kwargs == [{"raise_exception": True, "auto_retry": False}]


def _security_list_record(code: bytes, name: bytes) -> bytes:
    assert len(code) == 6
    assert len(name) == 8
    return struct.pack("<6sH8s4sBI4s", code, 100, name, b"\x00" * 4, 2, 0, b"\x00" * 4)


def test_security_list_repairs_only_incomplete_gbk_tail_and_keeps_all_rows(
    monkeypatch,
) -> None:
    response = (
        struct.pack("<H", 2)
        + _security_list_record(b"600000", "浦发银行".encode("gbk"))
        + _security_list_record(b"880001", b"ChatGPT\xb8")
    )

    monkeypatch.setattr(
        _CompatGetSecurityList,
        "call_api",
        lambda command: command.parseResponse(response),
    )
    api = TdxHqMacCompatAPI(raise_exception=True, auto_retry=False)
    rows = api.get_security_list(1, 0)

    assert [row["code"] for row in rows] == ["600000", "880001"]
    assert [row["name"] for row in rows] == ["浦发银行", "ChatGPT"]
    assert "_tdx_name_tail_truncated" not in rows[0]
    assert rows[1]["_tdx_name_tail_truncated"] is True
    assert rows[1]["_tdx_name_raw_hex"] == b"ChatGPT\xb8".hex()


def test_security_list_rejects_invalid_gbk_inside_fixed_name() -> None:
    response = (
        struct.pack("<H", 1)
        + _security_list_record(b"880001", b"ABC\xffDEF\x00")
    )

    with pytest.raises(UnicodeDecodeError):
        _CompatGetSecurityList(None).parseResponse(response)


def test_security_list_rejects_truncated_body() -> None:
    response = (
        struct.pack("<H", 1)
        + _security_list_record(b"600000", "浦发银行".encode("gbk"))[:-1]
    )

    with pytest.raises(TdxSecurityListProtocolError, match="body_size_mismatch"):
        _CompatGetSecurityList(None).parseResponse(response)

