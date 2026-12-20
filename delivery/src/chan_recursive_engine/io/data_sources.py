from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping

from .mt5_chunked import fetch_mt5_klines_chunked


SUPPORTED_DATA_SOURCES = {"file", "mt5", "baostock", "tdx", "yfinance"}
_TDX_REJECTED_RESPONSE_ROOT = Path(__file__).resolve().parents[4] / "var/a_share/diagnostics/tdx_rejected"


class TdxTransportError(ConnectionError):
    """TDX endpoint/connectivity failure eligible for bounded retry.

    This is deliberately distinct from provider protocol/data-shape errors.
    Callers must not infer retryability from an arbitrary ``RuntimeError``
    message.
    """


class TdxNoDataError(RuntimeError):
    """The endpoint is reachable but has no bars for this symbol/range.

    No-data is retryable within one bounded fetch so another host can be
    tried, but it is not evidence that the endpoint is unhealthy globally.
    """


class TdxProviderDataError(ValueError):
    """A CN pytdx row violates the provider numeric contract.

    This is intentionally a protocol/data error rather than a transport
    failure.  Callers must fail closed instead of rotating to another host or
    silently coercing the value to zero.
    """

BASE_LEVEL_ALIASES = {
    "1H": "60M",
}

CANONICAL_BASE_LEVELS = ("1M", "5M", "15M", "30M", "60M", "4H", "1D")

# pytdx uses the smallest normalised float as a wire-level zero in a handful
# of CN responses.  Only this exact value is admissible as a zero sentinel;
# arbitrary tiny values are usually parser/provider corruption and remain
# rejected by the boundary.
TDX_CN_ZERO_SENTINEL = 2 ** -127
# Keep the provider sentinel as an exact Decimal as well as the historical
# float compatibility constant above.  ``str(float)`` is rounded and must not
# be used for the identity check; ``Decimal.from_float`` preserves the exact
# binary value of the power-of-two wire sentinel.
TDX_CN_ZERO_SENTINEL_DECIMAL = Decimal(
    "5.8774717541114375398436826861112283890933277838604376075437585313920862972736358642578125E-39"
)
TDX_CN_ZERO_SENTINEL_DECIMAL_TEXT = Decimal(str(TDX_CN_ZERO_SENTINEL))
TDX_CN_TINY_THRESHOLD = 1e-12
_TDX_CN_PROVIDER_SUMMARY: dict[str, dict[str, Any]] = {}
_TDX_CN_PROVIDER_SUMMARY_LOCK = threading.Lock()


def _tdx_cn_summary(symbol: str) -> dict[str, Any]:
    key = str(symbol or "").strip().lower()
    with _TDX_CN_PROVIDER_SUMMARY_LOCK:
        current = _TDX_CN_PROVIDER_SUMMARY.setdefault(
            key,
            {
                "symbol": key,
                "rows_seen": 0,
                "values_seen": 0,
                "zero_sentinel_count": 0,
                "rejected_count": 0,
                "rejected_by_reason": {},
            },
        )
        return current


def reset_tdx_cn_provider_summary() -> None:
    """Clear process-local CN provider diagnostics (test/maintenance hook)."""

    with _TDX_CN_PROVIDER_SUMMARY_LOCK:
        _TDX_CN_PROVIDER_SUMMARY.clear()


def parse_decimal_exact(value: Any, *, field: str = "value") -> Decimal:
    """Parse a provider/cache numeric value without float-rounding it first."""

    if value is None or isinstance(value, bool):
        raise ValueError(f"{field} is not numeric")
    try:
        if isinstance(value, float):
            # Ordinary JSON/Python floats retain their shortest decimal text
            # for overlap comparisons.  The sole exception is the provider's
            # power-of-two sentinel, whose binary representation is exact and
            # therefore deserves ``Decimal.from_float`` identity handling.
            if value == TDX_CN_ZERO_SENTINEL:
                number = TDX_CN_ZERO_SENTINEL_DECIMAL
            else:
                number = Decimal(str(value).strip())
        elif isinstance(value, Decimal):
            number = value
        else:
            number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{field} is not numeric") from exc
    if not number.is_finite():
        raise ValueError(f"{field} is not finite")
    return number


def is_tdx_cn_zero_sentinel(value: Any) -> bool:
    """Return true only for the exact canonical CN provider sentinel."""

    try:
        parsed = parse_decimal_exact(value, field="tdx_cn_value")
        return parsed in {TDX_CN_ZERO_SENTINEL_DECIMAL, TDX_CN_ZERO_SENTINEL_DECIMAL_TEXT}
    except ValueError:
        return False


def tdx_cn_provider_summary(symbol: str | None = None) -> dict[str, Any]:
    """Return a copy of per-symbol CN pytdx normalization diagnostics."""

    with _TDX_CN_PROVIDER_SUMMARY_LOCK:
        if symbol is None:
            return {key: deepcopy(value) for key, value in _TDX_CN_PROVIDER_SUMMARY.items()}
        key = str(symbol or "").strip().lower()
        value = _TDX_CN_PROVIDER_SUMMARY.get(key)
        return deepcopy(value) if value is not None else {}


def _tdx_cn_numeric(
    value: Any,
    *,
    field: str,
    symbol: str,
    row_index: int,
    allow_zero_sentinel: bool = False,
) -> float:
    """Parse one CN pytdx numeric field without lossy coercion."""

    summary = _tdx_cn_summary(symbol)
    with _TDX_CN_PROVIDER_SUMMARY_LOCK:
        summary["values_seen"] = int(summary.get("values_seen", 0)) + 1
    reason = ""
    number: float | None = None
    decimal_value: Decimal | None = None
    if value is None or isinstance(value, bool):
        reason = "missing" if value is None else "boolean"
    else:
        try:
            decimal_value = parse_decimal_exact(value, field=field)
        except ValueError as exc:
            reason = "not_numeric" if "not numeric" in str(exc) else "not_finite"
        if decimal_value is not None:
            if not decimal_value.is_finite():
                reason = "not_finite"
            elif decimal_value < 0:
                reason = "negative"
            else:
                try:
                    number = float(decimal_value)
                except (TypeError, ValueError, OverflowError):
                    reason = "not_finite"
                if number is not None and not math.isfinite(number):
                    reason = "not_finite"
                elif allow_zero_sentinel and is_tdx_cn_zero_sentinel(decimal_value):
                    with _TDX_CN_PROVIDER_SUMMARY_LOCK:
                        summary["zero_sentinel_count"] = int(summary.get("zero_sentinel_count", 0)) + 1
                    return 0.0
                elif decimal_value != 0 and abs(decimal_value) < Decimal(str(TDX_CN_TINY_THRESHOLD)):
                    reason = "tiny_nonzero"
    if reason:
        with _TDX_CN_PROVIDER_SUMMARY_LOCK:
            summary["rejected_count"] = int(summary.get("rejected_count", 0)) + 1
            by_reason = summary.setdefault("rejected_by_reason", {})
            by_reason[reason] = int(by_reason.get(reason, 0)) + 1
        raise TdxProviderDataError(
            f"tdx_cn_provider_invalid_value: symbol={symbol}; row={row_index}; field={field}; reason={reason}"
        )
    # ``number`` is necessarily present here; keep the assertion local so a
    # future edit cannot accidentally turn a rejected value into an implicit
    # zero.
    assert number is not None
    return number

SUPPORTED_BASE_LEVELS_BY_SOURCE = {
    "mt5": {"1M", "5M", "15M", "30M", "60M", "4H", "1D"},
    "baostock": {"5M", "15M", "30M", "60M", "4H", "1D"},
    "tdx": {"1M", "5M", "15M", "30M", "60M", "4H", "1D"},
    "yfinance": {"1M", "5M", "15M", "30M", "60M", "4H", "1D"},
}


def normalize_data_source(data_source: str) -> str:
    text = str(data_source or "").strip().lower()
    if text not in SUPPORTED_DATA_SOURCES:
        supported = ", ".join(sorted(SUPPORTED_DATA_SOURCES))
        raise ValueError(f"unsupported data source: {data_source}; supported={supported}")
    return text


def normalize_base_level(base_level: str) -> str:
    level = str(base_level or "").strip().upper()
    if not level:
        raise ValueError("base level is required")
    return BASE_LEVEL_ALIASES.get(level, level)


def supported_base_levels_for_source(data_source: str) -> tuple[str, ...]:
    source = normalize_data_source(data_source)
    if source == "file":
        return CANONICAL_BASE_LEVELS
    supported = SUPPORTED_BASE_LEVELS_BY_SOURCE.get(source, set())
    return tuple(level for level in CANONICAL_BASE_LEVELS if level in supported)


def supported_data_sources_text() -> str:
    return "/".join(sorted(SUPPORTED_DATA_SOURCES))


def supported_base_levels_text(data_source: str | None = None) -> str:
    if data_source is None:
        return "/".join(CANONICAL_BASE_LEVELS)
    return "/".join(supported_base_levels_for_source(data_source))


def resolve_market(*, data_source: str, market: str) -> str:
    text = str(market or "").strip().lower()
    if text and text != "auto":
        return text
    if data_source == "mt5":
        return "global"
    if data_source == "yfinance":
        return "us"
    return "cn"


def validate_source_level(*, data_source: str, base_level: str) -> str:
    level = normalize_base_level(base_level)
    if data_source == "file":
        return level
    supported = SUPPORTED_BASE_LEVELS_BY_SOURCE.get(data_source, set())
    if level not in supported:
        text = ", ".join(sorted(supported))
        raise ValueError(f"data source {data_source} does not support base level {level}; supported={text}")
    return level


def fetch_klines_from_source(
    *,
    data_source: str,
    symbol: str,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    chunk_days: int = 14,
    market: str = "auto",
    instrument: str = "stock",
    max_retry: int = 3,
    max_bars: int = 120000,
    yfinance_auto_adjust: bool = False,
    evidence_sink: Callable[[Mapping[str, Any]], None] | None = None,
    retry_invalid_5m_end: bool = False,
) -> list[dict[str, Any]]:
    source = normalize_data_source(data_source)
    level = validate_source_level(data_source=source, base_level=base_level)
    resolved_market = resolve_market(data_source=source, market=market)

    if source == "mt5":
        return fetch_mt5_klines_chunked(
            symbol=symbol,
            base_level=level,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            chunk_days=chunk_days,
        )
    if source == "baostock":
        return fetch_baostock_klines(
            symbol=symbol,
            base_level=level,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            max_retry=max_retry,
        )
    if source == "tdx":
        return fetch_tdx_klines(
            symbol=symbol,
            base_level=level,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            market=resolved_market,
            instrument=instrument,
            max_retry=max_retry,
            max_bars=max_bars,
            evidence_sink=evidence_sink,
            retry_invalid_5m_end=retry_invalid_5m_end,
        )
    if source == "yfinance":
        return fetch_yfinance_klines(
            symbol=symbol,
            base_level=level,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            market=resolved_market,
            max_retry=max_retry,
            auto_adjust=bool(yfinance_auto_adjust),
        )
    raise RuntimeError(f"unsupported source flow: {source}")


def _parse_any_datetime(inp: str) -> datetime | None:
    text = str(inp or "").strip()
    if not text:
        return None
    normalized = text.replace("T", " ").replace(".000", "").replace("Z", "")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y%m%d%H%M%S",
        "%Y%m%d%H%M",
        "%Y-%m-%d",
        "%Y%m%d",
    ):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    digits = "".join(ch for ch in normalized if ch.isdigit())
    for length, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M"), (8, "%Y%m%d")):
        if len(digits) < length:
            continue
        try:
            return datetime.strptime(digits[:length], fmt)
        except ValueError:
            continue
    return None


def _float_or_zero(value: Any) -> float:
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except Exception:
        return 0.0


def _build_row(*, timestamp: datetime, open_: Any, high: Any, low: Any, close: Any, volume: Any, symbol: str) -> dict[str, Any]:
    return {
        "time": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
        "open": _float_or_zero(open_),
        "high": _float_or_zero(high),
        "low": _float_or_zero(low),
        "close": _float_or_zero(close),
        "volume": _float_or_zero(volume),
        "symbol": str(symbol),
    }


def _aggregate_rows_to_4h(rows: list[dict[str, Any]], *, symbol: str) -> list[dict[str, Any]]:
    if not rows:
        return []

    bucket_data: dict[datetime, dict[str, Any]] = {}
    for row in rows:
        dt_val = _parse_any_datetime(str(row.get("time", "")))
        if dt_val is None:
            continue
        hour_floor = int(dt_val.hour // 4) * 4
        bucket = dt_val.replace(hour=hour_floor, minute=0, second=0, microsecond=0)
        current = bucket_data.get(bucket)
        if current is None:
            bucket_data[bucket] = {
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0.0)),
            }
            continue
        current["high"] = max(float(current["high"]), float(row["high"]))
        current["low"] = min(float(current["low"]), float(row["low"]))
        current["close"] = float(row["close"])
        current["volume"] = float(current["volume"]) + float(row.get("volume", 0.0))

    return [
        _build_row(
            timestamp=bucket,
            open_=item["open"],
            high=item["high"],
            low=item["low"],
            close=item["close"],
            volume=item["volume"],
            symbol=symbol,
        )
        for bucket, item in sorted(bucket_data.items(), key=lambda pair: pair[0])
    ]


def _normalize_baostock_symbol(symbol: str) -> str:
    text = str(symbol or "").strip().lower()
    if not text:
        return ""
    if "." in text:
        prefix, code = text.split(".", 1)
        digits = "".join(ch for ch in code if ch.isdigit())
        if prefix in {"sh", "sz", "bj"} and len(digits) == 6:
            return f"{prefix}.{digits}"
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) == 6:
        prefix = "sh" if digits[0] in {"5", "6", "9"} else "sz"
        return f"{prefix}.{digits}"
    return text


def _parse_baostock_row_dt(date_text: str, time_text: str) -> datetime | None:
    dt_val = _parse_any_datetime(time_text)
    if dt_val is not None:
        return dt_val
    return _parse_any_datetime(date_text)


def fetch_baostock_klines(
    *,
    symbol: str,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    max_retry: int = 3,
) -> list[dict[str, Any]]:
    code = _normalize_baostock_symbol(symbol)
    if not code:
        raise RuntimeError(f"invalid baostock symbol: {symbol}")

    try:
        import baostock as bs
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"baostock import failed: {exc}") from exc

    frequency = {"5M": "5", "15M": "15", "30M": "30", "60M": "60", "4H": "60", "1D": "d"}[base_level]
    start_date = start_dt.strftime("%Y-%m-%d")
    end_date = (end_dt_exclusive - timedelta(days=1)).strftime("%Y-%m-%d")
    if end_date < start_date:
        end_date = start_date
    fields = "date,time,open,high,low,close,volume"

    last_err = ""
    for attempt in range(1, max(1, int(max_retry)) + 1):
        login_info = bs.login()
        try:
            if getattr(login_info, "error_code", "0") != "0":
                raise RuntimeError(f"baostock login failed: {login_info.error_msg}")
            rs = bs.query_history_k_data_plus(
                code=code,
                fields=fields,
                start_date=start_date,
                end_date=end_date,
                frequency=frequency,
                adjustflag="2",
            )
            if rs.error_code != "0":
                raise RuntimeError(rs.error_msg)
            merged: dict[str, dict[str, Any]] = {}
            while rs.error_code == "0" and rs.next():
                row_data = rs.get_row_data()
                if not row_data:
                    continue
                row = dict(zip(fields.split(","), row_data))
                dt_val = _parse_baostock_row_dt(str(row.get("date", "")), str(row.get("time", "")))
                if dt_val is None or dt_val < start_dt or dt_val >= end_dt_exclusive:
                    continue
                key = dt_val.strftime("%Y-%m-%d %H:%M:%S")
                merged[key] = _build_row(
                    timestamp=dt_val,
                    open_=row.get("open"),
                    high=row.get("high"),
                    low=row.get("low"),
                    close=row.get("close"),
                    volume=row.get("volume"),
                    symbol=code,
                )
            rows = [merged[item] for item in sorted(merged.keys())]
            if base_level == "4H":
                rows = _aggregate_rows_to_4h(rows, symbol=code)
                filtered: list[dict[str, Any]] = []
                for row in rows:
                    dt_val = _parse_any_datetime(str(row.get("time", "")))
                    if dt_val is None or dt_val < start_dt or dt_val >= end_dt_exclusive:
                        continue
                    filtered.append(row)
                rows = filtered
            return rows
        except Exception as exc:
            last_err = str(exc)
            if attempt < max_retry:
                time.sleep(0.8)
        finally:
            try:
                bs.logout()
            except Exception:
                pass
    raise RuntimeError(last_err or "baostock fetch failed")


_TDX_EX_HOSTS = [
    ("47.112.95.207", 7720),
    ("218.75.75.18", 7720),
    ("58.49.110.76", 7720),
    ("112.74.214.43", 7727),
    ("47.107.75.159", 7727),
    ("106.14.95.149", 7727),
]

_TDX_HQ_HEALTHY_SECONDS = 300.0
_TDX_HQ_QUARANTINE_SECONDS = 900.0
_TDX_HQ_PROBE_SYMBOLS = (
    (1, "600000"),
    (0, "000001"),
    (1, "688111"),
)
_TDX_HQ_HEALTH_LOCK = threading.Lock()
_TDX_HQ_HEALTHY_UNTIL: dict[tuple[str, int], float] = {}
_TDX_HQ_QUARANTINED_UNTIL: dict[tuple[str, int], float] = {}


def _market_timezone(market: str) -> str:
    if market == "us":
        return "America/New_York"
    if market == "hk":
        return "Asia/Hong_Kong"
    if market == "cn":
        return "Asia/Shanghai"
    return "UTC"


def _load_pytdx_exhq():
    try:
        from pytdx.exhq import TDXParams, TdxExHq_API  # type: ignore

        return TdxExHq_API, TDXParams
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"pytdx.exhq import failed: {exc}") from exc


def _load_pytdx_hq():
    try:
        from pytdx.config.hosts import hq_hosts  # type: ignore
        from pytdx.params import TDXParams  # type: ignore

        from .tdx_hq_compat import TdxHqMacCompatAPI

        return TdxHqMacCompatAPI, TDXParams, list(hq_hosts)
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"pytdx.hq import failed: {exc}") from exc


def _connect_tdx_ex(max_retry: int):
    TdxExHq_API, _ = _load_pytdx_exhq()
    last_err = ""
    last_failure: BaseException | None = None
    last_failure_transport = False
    for _ in range(max_retry):
        for host, port in _TDX_EX_HOSTS:
            api = TdxExHq_API(raise_exception=False, auto_retry=False)
            try:
                if api.connect(host, port, time_out=1.2):
                    setattr(api, "_chan_tdx_endpoint", (str(host), int(port)))
                    return api
                last_err = f"tdx_ex_connect_failed: host={host}:{port}"
                # pytdx's ``raise_exception=False`` returns False for a
                # failed socket connect rather than exposing the exception.
                last_failure = None
                last_failure_transport = True
            except Exception as exc:
                last_err = str(exc)
                last_failure = exc
                last_failure_transport = _is_explicit_tdx_transport_exception(exc)
                # A provider/runtime/schema error is not endpoint transport.
                # It must not rotate to another host or be hidden by a later
                # retry: doing so turns a deterministic protocol defect into
                # an apparently healthy scan with mixed provider semantics.
                if not last_failure_transport:
                    try:
                        api.disconnect()
                    except Exception:
                        pass
                    raise
            try:
                api.disconnect()
            except Exception:
                pass
    message = f"tdx_ex_connect_failed: {last_err or 'unable to connect pytdx ex host'}"
    if last_failure_transport:
        if last_failure is not None:
            raise _tdx_transport_error(message, last_failure) from last_failure
        raise TdxTransportError(message)
    if last_failure is not None:
        raise last_failure
    raise RuntimeError(message)


def _tdx_hq_start_index(
    *,
    symbol: str,
    attempt: int,
    host_count: int,
) -> int:
    count = max(0, int(host_count))
    if count == 0:
        return 0
    digest = hashlib.sha256(str(symbol).encode("utf-8")).digest()
    base = int.from_bytes(digest[:8], byteorder="big", signed=False)
    return (base + max(0, int(attempt) - 1)) % count


def _tdx_hq_endpoint(api: Any) -> tuple[str, int] | None:
    endpoint = getattr(api, "_chan_tdx_endpoint", None)
    if (
        isinstance(endpoint, tuple)
        and len(endpoint) == 2
        and isinstance(endpoint[0], str)
    ):
        try:
            return endpoint[0], int(endpoint[1])
        except (TypeError, ValueError):
            return None
    return None


def _tdx_hq_mark_healthy(endpoint: tuple[str, int]) -> None:
    now = time.monotonic()
    with _TDX_HQ_HEALTH_LOCK:
        _TDX_HQ_HEALTHY_UNTIL[endpoint] = now + _TDX_HQ_HEALTHY_SECONDS
        _TDX_HQ_QUARANTINED_UNTIL.pop(endpoint, None)


def _tdx_hq_mark_unhealthy(
    endpoint: tuple[str, int] | None,
    *,
    quarantine_seconds: float = _TDX_HQ_QUARANTINE_SECONDS,
) -> None:
    if endpoint is None:
        return
    now = time.monotonic()
    with _TDX_HQ_HEALTH_LOCK:
        _TDX_HQ_HEALTHY_UNTIL.pop(endpoint, None)
        _TDX_HQ_QUARANTINED_UNTIL[endpoint] = now + max(
            1.0,
            float(quarantine_seconds),
        )


def _tdx_hq_health_snapshot() -> tuple[set[tuple[str, int]], set[tuple[str, int]]]:
    now = time.monotonic()
    with _TDX_HQ_HEALTH_LOCK:
        for endpoint, deadline in list(_TDX_HQ_HEALTHY_UNTIL.items()):
            if deadline <= now:
                _TDX_HQ_HEALTHY_UNTIL.pop(endpoint, None)
        for endpoint, deadline in list(_TDX_HQ_QUARANTINED_UNTIL.items()):
            if deadline <= now:
                _TDX_HQ_QUARANTINED_UNTIL.pop(endpoint, None)
        healthy = {
            endpoint
            for endpoint, deadline in _TDX_HQ_HEALTHY_UNTIL.items()
            if deadline > now
        }
        quarantined = {
            endpoint
            for endpoint, deadline in _TDX_HQ_QUARANTINED_UNTIL.items()
            if deadline > now
        }
    return healthy, quarantined


def _is_pytdx_transport_exception(exc: BaseException) -> bool:
    """Recognize only pytdx's documented connection exception type."""
    cls = type(exc)
    return (
        cls.__name__ == "TdxConnectionError"
        and str(cls.__module__ or "").startswith("pytdx.")
    )


def _is_explicit_tdx_transport_exception(exc: BaseException) -> bool:
    """Return true only for typed/socket transport failures.

    Do not use message substring matching here.  A provider ``RuntimeError``
    containing words such as ``connect`` or ``timeout`` may be a protocol or
    schema failure and must remain non-retryable.
    """
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (TimeoutError, ConnectionError, OSError)) or _is_pytdx_transport_exception(current):
            return True
        cls = type(current)
        if str(cls.__module__ or "") == "pytdx.parser.base" and cls.__name__ in {
            "SendRequestPkgFails",
            "ResponseHeaderRecvFails",
            "ResponseRecvFails",
        }:
            return True
        if (
            str(cls.__module__ or "") == "pytdx.errors"
            and cls.__name__ == "TdxFunctionCallError"
        ):
            nested = getattr(current, "original_exception", None)
            current = nested if isinstance(nested, BaseException) else None
        else:
            current = None
    return False


def _tdx_transport_error(message: str, cause: BaseException | None = None) -> TdxTransportError:
    error = TdxTransportError(message)
    if cause is not None:
        error.__cause__ = cause
    return error


def _tdx_hq_probe(api: Any, params_obj: Any) -> bool:
    successes = 0
    for market_id, code in _TDX_HQ_PROBE_SYMBOLS:
        try:
            bars = api.get_security_bars(
                category=int(params_obj.KLINE_TYPE_5MIN),
                market=market_id,
                code=code,
                start=0,
                count=2,
            )
        except Exception as exc:
            if _is_explicit_tdx_transport_exception(exc):
                raise _tdx_transport_error(
                    f"tdx_hq_probe_transport: {exc}",
                    exc,
                ) from exc
            # A pytdx function/protocol/schema error is not host transport;
            # propagate it so the caller cannot silently rotate past a bad
            # provider response.
            raise
        if bars:
            successes += 1
        if successes >= 2:
            return True
    return False


def _tdx_error_is_transport_failure(exc: BaseException) -> bool:
    """Only quarantine a host for transport/connectivity failures.

    A valid host can legitimately return no bars for a symbol or requested
    range.  Treating those data-shape outcomes as host health failures causes
    every symbol to rotate away from healthy servers and contaminates the
    quarantine state.
    """
    return _is_explicit_tdx_transport_exception(exc)


def _tdx_error_is_protocol_failure(exc: BaseException) -> bool:
    """Identify provider protocol/schema failures that must fail immediately.

    Empty pages/ranges are valid symbol-level data outcomes and retain the
    bounded host/attempt retry behavior.  Everything else that is not an
    explicit transport exception is a protocol contract failure: rotating or
    retrying it would hide a deterministic parser/provider defect.
    """
    if isinstance(exc, TdxNoDataError) or _tdx_error_is_transport_failure(exc):
        return False
    text = str(exc or "").strip().lower()
    if text.startswith(
        (
            "tdx_empty_first_page",
            "tdx_empty_response",
            "tdx_no_rows_in_requested_range",
        )
    ):
        return False
    return True


def _connect_tdx_hq(
    max_retry: int,
    *,
    start_index: int = 0,
    exclude_endpoints: set[tuple[str, int]] | None = None,
):
    TdxHq_API, params_obj, hosts = _load_pytdx_hq()
    last_err = ""
    last_failure: BaseException | None = None
    last_failure_transport = False
    if not hosts:
        raise RuntimeError("tdx_hq_connect_failed: pytdx hq host list empty")
    host_rows = list(hosts[:120])
    excluded = set(exclude_endpoints or set())
    offset = int(start_index) % len(host_rows)
    rotated = [*host_rows[offset:], *host_rows[:offset]]
    for _ in range(max(1, int(max_retry))):
        healthy, quarantined = _tdx_hq_health_snapshot()
        candidates = [
            item
            for item in rotated
            if (str(item[1]), int(item[2])) in healthy
            and (str(item[1]), int(item[2])) not in quarantined
            and (str(item[1]), int(item[2])) not in excluded
        ]
        candidates.extend(
            item
            for item in rotated
            if (str(item[1]), int(item[2])) not in healthy
            and (str(item[1]), int(item[2])) not in quarantined
            and (str(item[1]), int(item[2])) not in excluded
        )
        if not candidates:
            # Process-wide quarantine is transport state, not symbol-level
            # no-data.  Once every endpoint is quarantined, fail with the
            # typed transport boundary so the caller classifies the *next*
            # symbol as transient/retryable instead of silently returning an
            # empty/deterministic result.  ``excluded`` remains fetch-local
            # and retains the old no-data classification when healthy hosts
            # still exist globally.
            non_quarantined = [
                item
                for item in rotated
                if (str(item[1]), int(item[2])) not in quarantined
                and (str(item[1]), int(item[2])) not in excluded
            ]
            if quarantined and not non_quarantined:
                raise TdxTransportError(
                    "tdx_hq_all_endpoints_quarantined_for_fetch"
                )
            if excluded:
                raise TdxNoDataError(
                    "tdx_no_data_all_endpoints_excluded_for_fetch"
                )
            if quarantined:
                raise TdxTransportError(
                    "tdx_hq_all_endpoints_quarantined_for_fetch"
                )
        for item in candidates:
            host = str(item[1])
            port = int(item[2])
            endpoint = (host, port)
            api = TdxHq_API(raise_exception=True, auto_retry=False)
            try:
                connected = api.connect(host, port, time_out=1.2)
                if connected:
                    if endpoint not in healthy and not _tdx_hq_probe(
                        api,
                        params_obj,
                    ):
                        last_err = (
                            "tdx_hq_probe_empty: "
                            f"host={host}:{port}"
                        )
                        last_failure = TdxNoDataError(last_err)
                        last_failure_transport = False
                        # A probe with no bars is a data outcome, not global
                        # endpoint quarantine.  The caller may exclude this
                        # endpoint for the current bounded fetch only.
                    else:
                        _tdx_hq_mark_healthy(endpoint)
                        setattr(api, "_chan_tdx_endpoint", endpoint)
                        return api
                else:
                    last_err = (
                        "tdx_hq_connect_failed: "
                        f"host={host}:{port}"
                    )
                    # pytdx's ``raise_exception=False`` turns a failed socket
                    # connect into False.  This is the one non-exception path
                    # explicitly classified as transport at this boundary.
                    last_failure = None
                    last_failure_transport = True
                    _tdx_hq_mark_unhealthy(endpoint)
            except Exception as exc:
                last_err = str(exc)
                last_failure = exc
                last_failure_transport = _is_explicit_tdx_transport_exception(exc)
                # Quarantine only a typed/socket transport failure.  A
                # malformed protocol payload is a provider contract failure,
                # not evidence that the endpoint is unhealthy.
                if last_failure_transport:
                    _tdx_hq_mark_unhealthy(endpoint)
                else:
                    try:
                        api.disconnect()
                    except Exception:
                        pass
                    raise
            try:
                api.disconnect()
            except Exception:
                pass
    message = f"tdx_hq_connect_failed: {last_err or 'unable to connect pytdx hq host'}"
    if isinstance(last_failure, TdxNoDataError):
        raise last_failure
    if last_failure_transport:
        if last_failure is not None:
            raise _tdx_transport_error(message, last_failure) from last_failure
        raise TdxTransportError(message)
    if last_failure is not None:
        raise last_failure
    raise RuntimeError(message)


def _normalize_symbol_tdx_hk_us(symbol: str, market: str) -> str:
    text = str(symbol or "").strip().upper()
    if not text:
        return ""
    if market == "hk":
        core = text
        if core.endswith(".HK"):
            core = core[:-3]
        if core.startswith("HK."):
            core = core[3:]
        digits = "".join(ch for ch in core if ch.isdigit())
        return digits.zfill(5) if digits else ""
    if market == "us":
        core = text
        if core.startswith("US."):
            core = core[3:]
        if core.endswith(".US"):
            core = core[:-3]
        if ":" in core:
            core = core.split(":", 1)[-1]
        return core.replace("-", ".")
    return text


def _normalize_symbol_tdx_cn(symbol: str) -> tuple[int, str]:
    text = str(symbol or "").strip().lower()
    if not text:
        return -1, ""
    if "." in text:
        prefix, code = text.split(".", 1)
    else:
        digits = "".join(ch for ch in text if ch.isdigit())
        if len(digits) != 6:
            return -1, ""
        prefix = "sh" if digits[0] in {"5", "6", "9"} else "sz"
        code = digits
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) != 6:
        return -1, ""
    market = 1 if prefix == "sh" else 0 if prefix == "sz" else -1
    return market, digits


def _bars_per_day(*, market: str, base_level: str) -> int:
    table = {
        "cn": {"1M": 240, "5M": 48, "15M": 16, "30M": 8, "60M": 4, "4H": 4, "1D": 1},
        "hk": {"1M": 330, "5M": 66, "15M": 22, "30M": 11, "60M": 6, "4H": 6, "1D": 1},
        "us": {"1M": 390, "5M": 78, "15M": 26, "30M": 13, "60M": 7, "4H": 7, "1D": 1},
    }
    by_market = table.get(market, table["cn"])
    return int(by_market.get(base_level, 48))


def _tdx_evidence_sha(value: Any) -> str:
    return hashlib.sha256(
        str(value).encode("utf-8")
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _emit_tdx_evidence(sink: Callable[[Mapping[str, Any]], None] | None, event: Mapping[str, Any]) -> None:
    if sink is not None:
        sink(dict(event))


def _tdx_rejected_response_root() -> Path:
    override = str(os.environ.get("A_SHARE_DIAGNOSTICS_ROOT") or "").strip()
    if override:
        return Path(override).expanduser().resolve() / "tdx_rejected"
    return _TDX_REJECTED_RESPONSE_ROOT


def _persist_tdx_rejected_response(*, symbol: str, payload: Mapping[str, Any]) -> Path:
    """Save complete decoded pytdx pages before any endpoint replacement."""
    clock = datetime.now()
    market_id, code = _normalize_symbol_tdx_cn(symbol)
    directory = _tdx_rejected_response_root() / clock.strftime("%Y-%m-%d") / f"{'sh' if market_id == 1 else 'sz'}_{code}"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{clock.strftime('%H%M%S_%f')}_{uuid.uuid4().hex}.json"
    temporary = path.with_suffix(".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, indent=2, default=str, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return path


def fetch_tdx_klines(
    *,
    symbol: str,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    market: str = "cn",
    instrument: str = "stock",
    max_retry: int = 3,
    max_bars: int = 120000,
    evidence_sink: Callable[[Mapping[str, Any]], None] | None = None,
    retry_invalid_5m_end: bool = False,
) -> list[dict[str, Any]]:
    market_text = str(market or "").strip().lower()
    if market_text not in {"cn", "hk", "us"}:
        raise RuntimeError(f"tdx market unsupported: {market}; use cn/hk/us")

    use_hour_as_source = base_level == "4H"
    interval_level = (
        "1M"
        if base_level == "1M"
        else "5M"
        if base_level == "5M"
        else "15M"
        if base_level == "15M"
        else "30M"
        if base_level == "30M"
        else "60M"
        if base_level in {"60M", "4H"}
        else "1D"
    )

    def _category_from_params(params_obj: Any) -> int:
        if interval_level == "1M":
            return int(params_obj.KLINE_TYPE_1MIN)
        if interval_level == "5M":
            return int(params_obj.KLINE_TYPE_5MIN)
        if interval_level == "30M":
            return int(params_obj.KLINE_TYPE_30MIN)
        if interval_level == "15M":
            return int(params_obj.KLINE_TYPE_15MIN)
        if interval_level == "60M":
            return int(params_obj.KLINE_TYPE_1HOUR)
        return int(params_obj.KLINE_TYPE_DAILY)

    days = max(1, (end_dt_exclusive.date() - start_dt.date()).days + 1)
    bars_day = _bars_per_day(market=market_text, base_level=base_level)
    target_bars = min(int(max_bars), max(800, days * bars_day + bars_day * 18))
    chunk_size = 700
    last_err = ""
    last_exc: BaseException | None = None
    # These sets are scoped to this one bounded fetch.  In particular, a
    # symbol-level no-data response must rotate to another host without
    # poisoning the process-wide endpoint health cache.
    excluded_endpoints: set[tuple[str, int]] = set()
    retry_count = max(1, int(max_retry))
    session_recovery = bool(retry_invalid_5m_end) and market_text == "cn" and base_level == "5M"
    if session_recovery:
        # One shared budget for whole-batch fetches, including transport and
        # no-data retries. Never nest another loop around this recovery.
        retry_count = min(3, retry_count)
    rejected_responses: list[dict[str, Any]] = []
    session_failure: BaseException | None = None

    for attempt in range(1, retry_count + 1):
        api = None
        endpoint_text = "unknown"
        retry_session_failure = False
        try:
            if market_text == "cn":
                _, params_obj, hosts = _load_pytdx_hq()
                connect_kwargs = {
                    "max_retry": 1,
                    "start_index": _tdx_hq_start_index(
                        symbol=symbol,
                        attempt=attempt,
                        host_count=len(hosts),
                    ),
                    "exclude_endpoints": excluded_endpoints,
                }
                try:
                    api = _connect_tdx_hq(**connect_kwargs)
                except TypeError as exc:
                    # Keep compatibility with narrow test/maintenance adapters
                    # that implement the pre-rotation two-argument hook.
                    if "exclude_endpoints" not in str(exc):
                        raise
                    connect_kwargs.pop("exclude_endpoints", None)
                    api = _connect_tdx_hq(**connect_kwargs)
                endpoint = _tdx_hq_endpoint(api)
                if session_failure is not None and endpoint in excluded_endpoints:
                    # Narrow legacy connection adapters may ignore exclusions.
                    # Do not fetch from an endpoint already rejected here.
                    raise session_failure
                if endpoint is not None:
                    endpoint_text = f"{endpoint[0]}:{endpoint[1]}"
                category = _category_from_params(params_obj)
                if str(instrument or "").strip().lower() == "index":
                    market_id, code = _normalize_symbol_tdx_cn(symbol)
                    if market_id < 0 or not code:
                        raise RuntimeError(f"invalid cn index symbol for tdx: {symbol}")
                    fetch_method = lambda start, count: api.get_index_bars(
                        category=category,
                        market=market_id,
                        code=code,
                        start=start,
                        count=count,
                    )
                else:
                    market_id, code = _normalize_symbol_tdx_cn(symbol)
                    if market_id < 0 or not code:
                        raise RuntimeError(f"invalid cn stock symbol for tdx: {symbol}")
                    fetch_method = lambda start, count: api.get_security_bars(
                        category=category,
                        market=market_id,
                        code=code,
                        start=start,
                        count=count,
                    )
                symbol_out = f"{'sh' if market_id == 1 else 'sz'}.{code}"
            else:
                _, params_obj = _load_pytdx_exhq()
                api = _connect_tdx_ex(max_retry=1)
                endpoint = _tdx_hq_endpoint(api)
                if endpoint is not None:
                    endpoint_text = f"{endpoint[0]}:{endpoint[1]}"
                category = _category_from_params(params_obj)
                market_id = 74 if market_text == "us" else 31
                if str(instrument or "").strip().lower() == "index":
                    code = str(symbol or "").strip().upper()
                else:
                    code = _normalize_symbol_tdx_hk_us(symbol, market_text)
                if not code:
                    raise RuntimeError(f"invalid symbol for tdx {market_text}: {symbol}")
                fetch_method = lambda start, count: api.get_instrument_bars(
                    category=category,
                    market=market_id,
                    code=code,
                    start=start,
                    count=count,
                )
                symbol_out = code

            raw_bars: list[dict[str, Any]] = []
            raw_pages: list[dict[str, Any]] = []
            for start in range(0, int(target_bars), int(chunk_size)):
                bars = fetch_method(start, int(chunk_size))
                page_rows = list(bars or [])
                if session_recovery:
                    raw_pages.append({"start": start, "count_requested": int(chunk_size), "rows": page_rows})
                _emit_tdx_evidence(evidence_sink, {
                    "symbol": str(symbol),
                    "endpoint": endpoint_text,
                    "attempt": attempt,
                    "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt_exclusive.isoformat()},
                    "page": int(start // int(chunk_size)),
                    "raw_sha256": _tdx_evidence_sha(page_rows),
                    "normalized_sha256": _tdx_evidence_sha(page_rows),
                    "observed_at": datetime.now().isoformat(),
                    "count": len(page_rows),
                    "sentinel_count": sum(1 for row in page_rows if isinstance(row, Mapping) and is_tdx_cn_zero_sentinel(row.get("vol", row.get("trade", row.get("volume"))))),
                    "rejected": [],
                })
                if not bars:
                    if start == 0:
                        endpoint = _tdx_hq_endpoint(api)
                        endpoint_text = (
                            f"{endpoint[0]}:{endpoint[1]}"
                            if endpoint is not None
                            else "unknown"
                        )
                        raise TdxNoDataError(
                            "tdx_empty_first_page: "
                            f"symbol={symbol}; endpoint={endpoint_text}"
                        )
                    break
                raw_bars.extend(page_rows)
                if len(bars) < chunk_size:
                    break
                oldest = _parse_any_datetime(str(bars[0].get("datetime", "")))
                if oldest is not None and oldest <= (start_dt - timedelta(days=5)):
                    break

            if not raw_bars:
                raise TdxNoDataError(
                    f"tdx_empty_response: symbol={symbol}"
                )

            if market_text in {"us", "hk"}:
                from zoneinfo import ZoneInfo

                src_tz = ZoneInfo("Asia/Shanghai")
                dst_tz = ZoneInfo(_market_timezone(market_text))
            else:
                src_tz = None
                dst_tz = None

            merged: dict[str, dict[str, Any]] = {}
            if market_text == "cn":
                summary = _tdx_cn_summary(symbol)
                with _TDX_CN_PROVIDER_SUMMARY_LOCK:
                    summary["rows_seen"] = int(summary.get("rows_seen", 0)) + len(raw_bars)
            for row_index, row in enumerate(raw_bars):
                dt_val = _parse_any_datetime(str(row.get("datetime", "")))
                if dt_val is None:
                    continue
                if src_tz is not None and dst_tz is not None:
                    dt_val = dt_val.replace(tzinfo=src_tz).astimezone(dst_tz).replace(tzinfo=None)
                if dt_val < start_dt or dt_val >= end_dt_exclusive:
                    continue
                key = dt_val.strftime("%Y-%m-%d %H:%M:%S")
                if market_text == "cn":
                    # Do not use ``dict.get(..., 0)`` here: a missing provider
                    # field is invalid input, not a valid zero.  This branch
                    # covers both get_security_bars (stock) and
                    # get_index_bars (index); HK/US deliberately retain their
                    # existing conversion path below.
                    volume = (
                        row["vol"]
                        if "vol" in row
                        else row["trade"]
                        if "trade" in row
                        else row["volume"]
                        if "volume" in row
                        else None
                    )
                    open_value = _tdx_cn_numeric(
                        row.get("open"), field="open", symbol=symbol, row_index=row_index
                    )
                    high_value = _tdx_cn_numeric(
                        row.get("high"), field="high", symbol=symbol, row_index=row_index
                    )
                    low_value = _tdx_cn_numeric(
                        row.get("low"), field="low", symbol=symbol, row_index=row_index
                    )
                    close_value = _tdx_cn_numeric(
                        row.get("close"), field="close", symbol=symbol, row_index=row_index
                    )
                    volume_value = _tdx_cn_numeric(
                        volume,
                        field="volume",
                        symbol=symbol,
                        row_index=row_index,
                        allow_zero_sentinel=True,
                    )
                else:
                    open_value = row.get("open")
                    high_value = row.get("high")
                    low_value = row.get("low")
                    close_value = row.get("close")
                    volume_value = row.get("vol", row.get("trade", row.get("volume", 0.0)))
                merged[key] = _build_row(
                    timestamp=dt_val,
                    open_=open_value,
                    high=high_value,
                    low=low_value,
                    close=close_value,
                    volume=volume_value,
                    symbol=symbol_out,
                )
                if market_text == "cn" and interval_level == "5M":
                    from ..a_share.kline_cache import _valid_5m_session

                    if not _valid_5m_session(dt_val, bar_time_semantics="end"):
                        # Keep the failing provider evidence for the strict
                        # caller. Do not shift, discard, or accept the row.
                        merged[key]["_provider_time_evidence"] = {
                            "endpoint": endpoint_text, "attempt": attempt,
                            "raw_timestamp_fields": {field: row.get(field) for field in
                                ("datetime", "year", "month", "day", "hour", "minute")},
                            "response_sha256": _tdx_evidence_sha(raw_bars),
                            "raw_timestamp_occurrences": sum(
                                str(other.get("datetime")) == str(row.get("datetime")) for other in raw_bars),
                        }

            rows = [merged[item] for item in sorted(merged.keys())]
            if use_hour_as_source:
                rows = _aggregate_rows_to_4h(rows, symbol=symbol_out)
                filtered: list[dict[str, Any]] = []
                for row in rows:
                    dt_val = _parse_any_datetime(str(row.get("time", "")))
                    if dt_val is None or dt_val < start_dt or dt_val >= end_dt_exclusive:
                        continue
                    filtered.append(row)
                rows = filtered
            if not rows:
                raise TdxNoDataError(
                    "tdx_no_rows_in_requested_range: "
                    f"symbol={symbol}; "
                    f"start={start_dt.isoformat()}; "
                    f"end={end_dt_exclusive.isoformat()}"
                )
            if session_recovery:
                from ..a_share.kline_cache import KlineValidationError, validate_kline_rows

                try:
                    validate_kline_rows(rows, base_level="5M", bar_time_semantics="end", market="cn_sh_sz")
                except KlineValidationError as exc:
                    context = dict(getattr(exc, "failure_context", {}) or {})
                    invalid_time = _parse_any_datetime(str(context.get("invalid_time") or ""))
                    # Only this exact session error has an authorized recovery.
                    # OHLC, schema, other session times and semantics still fail.
                    if (context.get("code") == "invalid_5m_session" and invalid_time is not None
                            and str(context.get("invalid_time")).endswith("T13:00:00")):
                        payload = {
                            "schema_version": "tdx_rejected_5m_end_response_v1",
                            "response_format": "pytdx_decoded_pages",
                            "symbol": str(symbol), "endpoint": endpoint_text,
                            "attempt": attempt, "attempt_limit": retry_count,
                            "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt_exclusive.isoformat()},
                            "observed_at": datetime.now().isoformat(),
                            "error": str(exc), "failure_context": context,
                            "raw_sha256": _tdx_evidence_sha(raw_bars),
                            "raw_pages": raw_pages, "normalized_rows": rows,
                        }
                        try:
                            evidence_path = _persist_tdx_rejected_response(symbol=symbol, payload=payload)
                        except Exception as save_error:
                            context["evidence_save_error"] = f"{type(save_error).__name__}: {save_error}"
                            exc.failure_context = context
                            raise exc from save_error
                        rejected_responses.append({"attempt": attempt, "endpoint": endpoint_text,
                                                   "evidence_path": str(evidence_path), "error": str(exc)})
                        context["endpoint_recovery"] = {"attempt_limit": retry_count,
                            "rejected_responses": list(rejected_responses), "exhausted": attempt >= retry_count}
                        exc.failure_context = context
                        session_failure = exc
                        endpoint = _tdx_hq_endpoint(api)
                        if endpoint is not None:
                            excluded_endpoints.add(endpoint)
                            retry_session_failure = True
                    raise
            _emit_tdx_evidence(evidence_sink, {
                "symbol": str(symbol),
                "endpoint": endpoint_text,
                "attempt": attempt,
                "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt_exclusive.isoformat()},
                "page": "normalized",
                "raw_sha256": _tdx_evidence_sha(raw_bars),
                "normalized_sha256": _tdx_evidence_sha(rows),
                "observed_at": datetime.now().isoformat(),
                "count": len(rows),
                "sentinel_count": sum(1 for row in rows if is_tdx_cn_zero_sentinel(row.get("volume"))),
                "rejected": [],
                "endpoint_recovery": {"attempt_limit": retry_count, "rejected_responses": list(rejected_responses)},
            })
            return rows
        except Exception as exc:
            last_err = str(exc)
            last_exc = exc
            _emit_tdx_evidence(evidence_sink, {
                "symbol": str(symbol),
                "endpoint": endpoint_text,
                "attempt": attempt,
                "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt_exclusive.isoformat()},
                "page": "error",
                "raw_sha256": "",
                "normalized_sha256": "",
                "observed_at": datetime.now().isoformat(),
                "count": 0,
                "sentinel_count": 0,
                "rejected": [str(exc)],
            })
            if _tdx_error_is_transport_failure(exc):
                if isinstance(exc, TdxTransportError):
                    last_exc = exc
                else:
                    last_exc = _tdx_transport_error(
                        f"tdx_transport: {exc}",
                        exc,
                    )
            if market_text == "cn" and api is not None and _tdx_error_is_transport_failure(exc):
                _tdx_hq_mark_unhealthy(_tdx_hq_endpoint(api))
            if isinstance(exc, TdxNoDataError) and market_text == "cn" and api is not None:
                endpoint = _tdx_hq_endpoint(api)
                if endpoint is not None:
                    excluded_endpoints.add(endpoint)
            # The narrowly checked 13:00 rejection is the sole validation
            # exception; its raw response was persisted before rotation.
            if not retry_session_failure and _tdx_error_is_protocol_failure(exc):
                raise
            if attempt < retry_count:
                time.sleep(0.8)
        finally:
            if api is not None:
                try:
                    api.disconnect()
                except Exception:
                    pass
    if session_failure is not None:
        # Keep a deterministic validation failure after the shared budget is
        # spent, preventing scanner/cache retry loops from restarting it.
        session_failure.failure_context["endpoint_recovery"]["exhausted"] = True
        raise session_failure
    if isinstance(last_exc, TdxTransportError):
        raise last_exc
    if last_exc is not None and _tdx_error_is_transport_failure(last_exc):
        raise _tdx_transport_error(
            f"tdx_transport: {last_err or last_exc}",
            last_exc,
        ) from last_exc
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(last_err or "tdx fetch failed")


def _load_yfinance():
    try:
        import yfinance as yf  # type: ignore

        return yf
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"yfinance import failed: {exc}") from exc


def _normalize_yf_symbol(symbol: str) -> str:
    text = str(symbol or "").strip()
    if not text:
        return text
    if text.upper() == "XAUUSD":
        return "XAUUSD=X"
    return text


def _normalize_yf_frame(df):
    import pandas as pd

    if df is None or getattr(df, "empty", True):
        return pd.DataFrame()
    frame = df.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    mapping = {str(col).strip().lower(): col for col in frame.columns}
    required = ["open", "high", "low", "close", "volume"]
    if any(item not in mapping for item in required):
        return pd.DataFrame()
    out = frame[[mapping["open"], mapping["high"], mapping["low"], mapping["close"], mapping["volume"]]].copy()
    out.columns = required
    out = out.dropna(subset=["open", "high", "low", "close"])
    return out


def fetch_yfinance_klines(
    *,
    symbol: str,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    market: str = "us",
    max_retry: int = 3,
    auto_adjust: bool = False,
) -> list[dict[str, Any]]:
    import pandas as pd
    from zoneinfo import ZoneInfo

    yf = _load_yfinance()
    symbol_in = _normalize_yf_symbol(symbol)
    interval_cfg = {
        "1M": ("1m", 7),
        "5M": ("5m", 59),
        "15M": ("15m", 59),
        "30M": ("30m", 59),
        "60M": ("60m", 120),
        "4H": ("60m", 120),
        "1D": ("1d", 365),
    }
    interval, chunk_days = interval_cfg[base_level]
    dst_tz = ZoneInfo(_market_timezone(market))

    merged: dict[str, dict[str, Any]] = {}
    non_empty_chunk_count = 0
    cursor = start_dt
    while cursor < end_dt_exclusive:
        chunk_end = min(cursor + timedelta(days=int(chunk_days)), end_dt_exclusive)
        last_err = ""
        frame = pd.DataFrame()
        for attempt in range(1, max(1, int(max_retry)) + 1):
            try:
                raw = yf.download(
                    symbol_in,
                    start=cursor,
                    end=chunk_end,
                    interval=interval,
                    auto_adjust=bool(auto_adjust),
                    progress=False,
                    threads=False,
                    prepost=False,
                )
                frame = _normalize_yf_frame(raw)
                break
            except Exception as exc:
                last_err = str(exc)
                if attempt < max_retry:
                    time.sleep(0.8)
        else:
            raise RuntimeError(last_err or f"yfinance download failed for chunk {cursor} -> {chunk_end}")

        if not frame.empty:
            non_empty_chunk_count += 1
            idx = pd.to_datetime(frame.index, utc=True, errors="coerce")
            valid_mask = ~idx.isna()
            if not valid_mask.all():
                frame = frame.loc[valid_mask]
                idx = idx[valid_mask]
            if not frame.empty:
                local_idx = idx.tz_convert(dst_tz).tz_localize(None)
                frame.index = local_idx
                for ts, row in frame.iterrows():
                    if ts < start_dt or ts >= end_dt_exclusive:
                        continue
                    key = ts.strftime("%Y-%m-%d %H:%M:%S")
                    merged[key] = _build_row(
                        timestamp=ts,
                        open_=row["open"],
                        high=row["high"],
                        low=row["low"],
                        close=row["close"],
                        volume=row["volume"],
                        symbol=symbol_in,
                    )
        cursor = chunk_end
        if cursor < end_dt_exclusive:
            time.sleep(0.25)

    rows = [merged[item] for item in sorted(merged.keys())]
    if base_level == "4H":
        rows = _aggregate_rows_to_4h(rows, symbol=symbol_in)
        filtered: list[dict[str, Any]] = []
        for row in rows:
            dt_val = _parse_any_datetime(str(row.get("time", "")))
            if dt_val is None or dt_val < start_dt or dt_val >= end_dt_exclusive:
                continue
            filtered.append(row)
        rows = filtered
    if not rows:
        if non_empty_chunk_count == 0:
            raise RuntimeError(
                f"yfinance returned no bars for {symbol_in}. "
                "可能是请求过频被限流，或该标的不支持此区间。"
            )
        raise RuntimeError(f"yfinance bars are empty after normalization for {symbol_in}")
    return rows


__all__ = [
    "CANONICAL_BASE_LEVELS",
    "BASE_LEVEL_ALIASES",
    "TDX_CN_ZERO_SENTINEL",
    "TDX_CN_ZERO_SENTINEL_DECIMAL",
    "TDX_CN_ZERO_SENTINEL_DECIMAL_TEXT",
    "TDX_CN_TINY_THRESHOLD",
    "SUPPORTED_DATA_SOURCES",
    "SUPPORTED_BASE_LEVELS_BY_SOURCE",
    "TdxProviderDataError",
    "TdxNoDataError",
    "TdxTransportError",
    "fetch_klines_from_source",
    "normalize_data_source",
    "normalize_base_level",
    "resolve_market",
    "supported_base_levels_for_source",
    "supported_base_levels_text",
    "supported_data_sources_text",
    "tdx_cn_provider_summary",
    "reset_tdx_cn_provider_summary",
    "parse_decimal_exact",
    "is_tdx_cn_zero_sentinel",
    "validate_source_level",
]
