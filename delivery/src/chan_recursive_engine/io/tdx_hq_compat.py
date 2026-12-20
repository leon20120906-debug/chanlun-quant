"""pytdx-compatible access to the TDX MAC K-line command.

The MAC request framing in this module is adapted from easy-tdx commit
4820b4a0496899ece0b8ca4d7f4d66a5159da7f8, specifically its
``SymbolBarCmd`` implementation.  easy-tdx is distributed under the MIT
License:

MIT License

Copyright (c) 2025-present easy-tdx contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import math
import struct
from codecs import getincrementaldecoder
from datetime import datetime
from numbers import Integral
from typing import Any

from pytdx.base_socket_client import update_last_ack_time
from pytdx.hq import TdxHq_API
from pytdx.parser.base import BaseParser
from pytdx.parser.get_security_list import GetSecurityList


_MAC_MESSAGE_ID = 0x122E
_MAC_PAGE_SIZE = 700
_PYTDX_MAX_KLINE_COUNT = 800
_MAC_RESPONSE_HEADER_SIZE = 33
_MAC_BAR_SIZE = 36

# pytdx and the MAC protocol use different identifiers for one-minute bars.
# Both pytdx daily aliases are accepted because installations in production
# expose either DAILY=4 or the legacy RI_K=9 value.
_PYTDX_TO_MAC_PERIOD = {
    0: 0,
    1: 1,
    2: 2,
    3: 3,
    4: 4,
    5: 5,
    6: 6,
    7: 7,
    8: 7,
    9: 4,
    10: 10,
    11: 11,
}
_INTRADAY_PYTDX_CATEGORIES = {0, 1, 2, 3, 7, 8}


class TdxMacProtocolError(ValueError):
    """The endpoint returned a MAC payload that violates the wire contract."""


class TdxSecurityListProtocolError(ValueError):
    """The endpoint returned a malformed standard security-list payload."""


def _required_int(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"{field} must be an integer")
    parsed = int(value)
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{field} must be between {minimum} and {maximum}")
    return parsed


def _required_code(value: Any) -> str:
    if not isinstance(value, str) or len(value) != 6 or not value.isascii() or not value.isdigit():
        raise ValueError("code must be a six-digit ASCII string")
    return value


class _MacSecurityBarsCmd(BaseParser):
    """Build and strictly parse one MAC K-line page."""

    def setParams(  # noqa: N802 - pytdx parser compatibility
        self,
        category: int,
        market: int,
        code: str,
        start: int,
        count: int,
    ) -> None:
        self.request_category = category
        self.market = market
        self.code = code
        self.start = start
        self.count = count
        self.mac_period = _PYTDX_TO_MAC_PERIOD[category]
        self.is_intraday = category in _INTRADAY_PYTDX_CATEGORIES

        body = struct.pack(
            "<H22sHHIHHbbbbH4s",
            market,
            code.encode("ascii"),
            self.mac_period,
            1,
            start,
            count,
            0,  # fq=0: preserve the existing unadjusted pytdx input contract.
            1,
            1,
            0,
            1,
            0,
            b"",
        )
        inner = struct.pack("<H", _MAC_MESSAGE_ID) + body
        self.send_pkg = struct.pack(
            "<BIBHH",
            0x1C,
            0,
            1,
            len(inner),
            len(inner),
        ) + inner

    def parseResponse(self, body_buf: bytes | bytearray) -> list[dict[str, Any]]:  # noqa: N802
        body = bytes(body_buf)
        if len(body) < _MAC_RESPONSE_HEADER_SIZE:
            raise TdxMacProtocolError(
                f"tdx_mac_short_header: expected>={_MAC_RESPONSE_HEADER_SIZE}; actual={len(body)}"
            )

        response_market = struct.unpack_from("<H", body, 0)[0]
        raw_code = body[2:24].split(b"\x00", 1)[0]
        try:
            response_code = raw_code.decode("ascii")
        except UnicodeDecodeError as exc:
            raise TdxMacProtocolError("tdx_mac_response_code_not_ascii") from exc
        response_category, _flag, response_count, response_start = struct.unpack_from(
            "<HBHI", body, 24
        )

        if response_market != self.market or response_code != self.code:
            raise TdxMacProtocolError(
                "tdx_mac_response_identity_mismatch: "
                f"expected={self.market}/{self.code}; actual={response_market}/{response_code}"
            )
        if response_category != self.mac_period:
            raise TdxMacProtocolError(
                "tdx_mac_response_category_mismatch: "
                f"expected={self.mac_period}; actual={response_category}"
            )
        if response_start != self.start:
            raise TdxMacProtocolError(
                "tdx_mac_response_start_mismatch: "
                f"expected={self.start}; actual={response_start}"
            )
        if response_count > self.count:
            raise TdxMacProtocolError(
                "tdx_mac_response_count_exceeds_request: "
                f"requested={self.count}; actual={response_count}"
            )

        expected_size = _MAC_RESPONSE_HEADER_SIZE + response_count * _MAC_BAR_SIZE
        if len(body) < expected_size:
            raise TdxMacProtocolError(
                f"tdx_mac_truncated_body: expected>={expected_size}; actual={len(body)}"
            )

        rows: list[dict[str, Any]] = []
        for index in range(response_count):
            offset = _MAC_RESPONSE_HEADER_SIZE + index * _MAC_BAR_SIZE
            (
                ymd,
                seconds,
                open_,
                high,
                low,
                close,
                amount,
                volume,
                float_shares,
            ) = struct.unpack_from("<II7f", body, offset)
            numeric_values = (open_, high, low, close, amount, volume, float_shares)
            if not all(math.isfinite(value) for value in numeric_values):
                raise TdxMacProtocolError(
                    f"tdx_mac_non_finite_bar: index={index}"
                )

            year = ymd // 10000
            month = (ymd % 10000) // 100
            day = ymd % 100
            if self.is_intraday:
                if seconds >= 24 * 60 * 60 or seconds % 60 != 0:
                    raise TdxMacProtocolError(
                        f"tdx_mac_invalid_seconds: index={index}; value={seconds}"
                    )
                hour = seconds // 3600
                minute = (seconds % 3600) // 60
            else:
                # Match pytdx.helper.get_datetime: daily and higher bars are
                # timestamped at the trading close, even though MAC sends 0.
                hour = 15
                minute = 0
            try:
                bar_time = datetime(year, month, day, hour, minute)
            except ValueError as exc:
                raise TdxMacProtocolError(
                    f"tdx_mac_invalid_bar_datetime: index={index}; ymd={ymd}; seconds={seconds}"
                ) from exc

            rows.append(
                {
                    "open": round(open_, 3),
                    "high": round(high, 3),
                    "low": round(low, 3),
                    "close": round(close, 3),
                    "vol": volume,
                    "amount": amount,
                    "datetime": bar_time.strftime("%Y-%m-%d %H:%M"),
                    "year": year,
                    "month": month,
                    "day": day,
                    "hour": hour,
                    "minute": minute,
                }
            )
        return rows


class _CompatGetSecurityList(GetSecurityList):
    """Repair only a GBK lead byte truncated by the fixed eight-byte name field."""

    def parseResponse(self, body_buf: bytes | bytearray):  # noqa: N802
        body = bytes(body_buf)
        if len(body) < 2:
            raise TdxSecurityListProtocolError(
                f"tdx_security_list_short_header: expected>=2; actual={len(body)}"
            )
        (count,) = struct.unpack_from("<H", body, 0)
        expected_size = 2 + count * 29
        if len(body) != expected_size:
            raise TdxSecurityListProtocolError(
                "tdx_security_list_body_size_mismatch: "
                f"expected={expected_size}; actual={len(body)}; count={count}"
            )

        repaired = bytearray(body)
        repairs: dict[int, dict[str, Any]] = {}
        decoder_factory = getincrementaldecoder("gbk")
        for index in range(count):
            name_start = 2 + index * 29 + 8
            name_end = name_start + 8
            raw_name = body[name_start:name_end]
            try:
                raw_name.decode("gbk")
            except UnicodeDecodeError as exc:
                if (
                    exc.end != len(raw_name)
                    or exc.reason != "incomplete multibyte sequence"
                ):
                    raise
                decoder = decoder_factory(errors="strict")
                decoder.decode(raw_name, final=False)
                pending, _ = decoder.getstate()
                if not pending or not raw_name.endswith(pending):
                    raise
                complete_length = len(raw_name) - len(pending)
                repaired[name_start + complete_length:name_end] = b"\x00" * len(pending)
                repairs[index] = {
                    "_tdx_name_tail_truncated": True,
                    "_tdx_name_raw_hex": raw_name.hex(),
                }

        rows = super().parseResponse(bytes(repaired))
        for index, evidence in repairs.items():
            rows[index].update(evidence)
        return rows


class TdxHqMacCompatAPI(TdxHq_API):
    """TdxHq_API with stock/index K-lines transported by MAC command 0x122E."""

    def _get_mac_bars(
        self,
        category: Any,
        market: Any,
        code: Any,
        start: Any,
        count: Any,
    ) -> list[dict[str, Any]]:
        parsed_category = _required_int(category, field="category", minimum=0, maximum=11)
        if parsed_category not in _PYTDX_TO_MAC_PERIOD:
            raise ValueError(f"unsupported pytdx K-line category: {parsed_category}")
        parsed_market = _required_int(market, field="market", minimum=0, maximum=1)
        parsed_code = _required_code(code)
        parsed_start = _required_int(start, field="start", minimum=0, maximum=0xFFFFFFFF)
        parsed_count = _required_int(
            count,
            field="count",
            minimum=0,
            maximum=_PYTDX_MAX_KLINE_COUNT,
        )
        if parsed_count == 0:
            return []

        all_rows: list[dict[str, Any]] = []
        fetched = 0
        while fetched < parsed_count:
            page_size = min(parsed_count - fetched, _MAC_PAGE_SIZE)
            command = _MacSecurityBarsCmd(self.client, lock=self.lock)
            command.setParams(
                parsed_category,
                parsed_market,
                parsed_code,
                parsed_start + fetched,
                page_size,
            )
            page = command.call_api()
            if not page:
                break
            all_rows = page + all_rows
            fetched += len(page)
            if len(page) < page_size:
                break
        return all_rows

    @update_last_ack_time
    def get_security_bars(self, category, market, code, start, count):
        return self._get_mac_bars(category, market, code, start, count)

    @update_last_ack_time
    def get_index_bars(self, category, market, code, start, count):
        return self._get_mac_bars(category, market, code, start, count)

    @update_last_ack_time
    def get_security_list(self, market, start):
        command = _CompatGetSecurityList(self.client, lock=self.lock)
        command.setParams(market, start)
        return command.call_api()

