from __future__ import annotations

import json
import math
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping

from chan_recursive_engine.io.data_sources import (
    TdxNoDataError, TdxTransportError, fetch_klines_from_source, parse_decimal_exact,
)

from .baostock_fallback import (
    BaoStockResponseError,
    BaoStockSessionNotUpdatedError,
    BaoStockTransportError,
    failed_response_error,
)
from .universe import normalize_cn_symbol


def parse_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip().replace(".000", "")
    try:
        iso_value = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(iso_value)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        return parsed
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    digits = "".join(ch for ch in text if ch.isdigit())
    for length, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M"), (8, "%Y%m%d")):
        if len(digits) >= length:
            try:
                return datetime.strptime(digits[:length], fmt)
            except ValueError:
                continue
    return None


class KlineValidationError(ValueError):
    """A cached OHLCV row violates the production cache contract."""


class KlineBatch(list):
    """List-compatible bars with batch-level source binding, never per-bar mixing."""
    def __init__(self, rows, provenance: Mapping[str, Any] | None = None):
        super().__init__(rows)
        self.provenance = dict(provenance or {})


def _number(value: Any, field: str, *, positive: bool = False) -> float:
    """Parse OHLCV without allowing decimal underflow to become zero."""

    # Volume arrives from providers as strings/Decimal values often enough
    # that converting to float first is unsafe: ``Decimal('1e-400')`` would
    # become ``0.0`` and pass a non-negative check.  Keep Decimal as the
    # contract representation through the finite/sign/tiny checks, then
    # convert only values that are safe to represent as a float.
    try:
        decimal_value = parse_decimal_exact(value, field=field)
    except ValueError as exc:
        raise KlineValidationError(f"{field} is not numeric") from exc
    if decimal_value < 0:
        raise KlineValidationError(f"{field} must be non-negative")
    if field == "volume" and decimal_value != 0 and abs(decimal_value) < Decimal("1e-12"):
        raise KlineValidationError(f"{field} is a non-zero sub-1e-12 value")
    try:
        number = float(decimal_value)
    except (OverflowError, ValueError) as exc:
        raise KlineValidationError(f"{field} overflows float range") from exc
    if not math.isfinite(number):
        raise KlineValidationError(f"{field} is not finite")
    if positive and number <= 0:
        raise KlineValidationError(f"{field} must be positive")
    return number


def _reject_json_constant(value: str) -> None:
    raise KlineValidationError(f"JSON numeric constant is non-finite: {value}")


def decode_cache_payload_bytes(raw: bytes) -> Any:
    """Decode cache bytes under the production UTF-8/BOM contract."""

    try:
        text = bytes(raw).decode("utf-8-sig")
    except (TypeError, UnicodeError) as exc:
        raise KlineValidationError("cache is not valid UTF-8") from exc
    try:
        payload = json.loads(text, parse_float=Decimal, parse_constant=_reject_json_constant)
    except KlineValidationError:
        raise
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise KlineValidationError(f"cache JSON is invalid: {exc}") from exc
    def _check(value: Any) -> None:
        if isinstance(value, float) and not math.isfinite(value):
            raise KlineValidationError("cache JSON contains non-finite numeric value")
        if isinstance(value, Decimal) and not value.is_finite():
            raise KlineValidationError("cache JSON contains non-finite numeric value")
        if isinstance(value, Mapping):
            for nested in value.values():
                _check(nested)
        elif isinstance(value, list):
            for nested in value:
                _check(nested)
    _check(payload)
    return payload


def _valid_5m_session(dt: datetime, *, bar_time_semantics: str = "end") -> bool:
    # A-share 5M timestamps may represent the bar open or end.  The lunch
    # break has no bars; each convention has an explicit legal grid.
    semantics = str(bar_time_semantics or "end").strip().lower()
    if semantics not in {"open", "end"}:
        raise KlineValidationError("bar_time_semantics must be 'open' or 'end'")
    minutes = dt.hour * 60 + dt.minute
    if dt.second != 0 or dt.microsecond != 0:
        return False
    if semantics == "open":
        morning_start, morning_end = 9 * 60 + 30, 11 * 60 + 25
        afternoon_start, afternoon_end = 13 * 60, 14 * 60 + 55
    else:
        morning_start, morning_end = 9 * 60 + 35, 11 * 60 + 30
        afternoon_start, afternoon_end = 13 * 60 + 5, 15 * 60
    morning = morning_start <= minutes <= morning_end
    afternoon = afternoon_start <= minutes <= afternoon_end
    if not (morning or afternoon):
        return False
    anchor = morning_start if morning else afternoon_start
    return (minutes - anchor) % 5 == 0


def validate_kline_rows(
    rows: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
    *,
    base_level: str = "5M",
    bar_time_semantics: str = "end",
    market: str = "cn_sh_sz",
) -> list[dict[str, Any]]:
    """Validate strict production OHLCV invariants without mutating input."""
    validated: list[dict[str, Any]] = []
    previous: datetime | None = None
    level = str(base_level or "5M").upper()
    for index, raw in enumerate(rows):
        if not isinstance(raw, Mapping):
            raise KlineValidationError(f"row {index} is not an object")
        dt = parse_datetime(raw.get("time") or raw.get("datetime") or raw.get("date"))
        if dt is None:
            raise KlineValidationError(f"row {index} has invalid time")
        if previous is not None and dt <= previous:
            raise KlineValidationError("kline times must be strictly increasing")
        previous = dt
        if level == "5M" and str(market or "cn_sh_sz").strip().lower() in {"cn", "cn_sh_sz", "sh_sz"} and not _valid_5m_session(dt, bar_time_semantics=bar_time_semantics):
            failure = KlineValidationError(f"invalid 5M Shanghai/Shenzhen session end: {dt}")
            failure.failure_context = {
                "code": "invalid_5m_session", "invalid_time": dt.isoformat(),
                "row_index": index, "bar_time_semantics": bar_time_semantics,
                "provider_time_evidence": dict(raw.get("_provider_time_evidence") or {}),
                "neighbor_rows": [dict(row) for row in rows[max(0, index - 1):index + 2]],
            }
            raise failure
        opened = _number(raw.get("open"), "open", positive=True)
        high = _number(raw.get("high"), "high", positive=True)
        low = _number(raw.get("low"), "low", positive=True)
        close = _number(raw.get("close"), "close", positive=True)
        volume = _number(raw.get("volume", 0.0), "volume")
        if volume < 0:
            raise KlineValidationError("volume must be non-negative")
        # A non-zero sub-picovalue volume is almost always a provider/parser
        # corruption (for example a scientific-notation underflow).  Exact
        # zero is valid for suspended/no-trade bars; tiny positive values are
        # not accepted into the production cache.
        if 0.0 < volume < 1e-12:
            raise KlineValidationError("volume is a non-zero sub-1e-12 value")
        if low > min(opened, close) or high < max(opened, close) or low > high:
            raise KlineValidationError(f"invalid OHLC relationship at row {index}")
        closed_dt = dt if str(bar_time_semantics or "end").strip().lower() == "end" else dt + timedelta(minutes=5)
        validated.append({
            "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "closed_at": closed_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "open": opened,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "symbol": str(raw.get("symbol") or ""),
        })
    return validated


def resolve_scan_dates(*, end_date: str = "", lookback_days: int = 183) -> tuple[datetime, datetime]:
    if str(end_date or "").strip():
        end_dt = datetime.strptime(str(end_date), "%Y-%m-%d") + timedelta(days=1)
    else:
        end_dt = datetime.now() + timedelta(days=1)
        end_dt = datetime(end_dt.year, end_dt.month, end_dt.day)
    start_dt = end_dt - timedelta(days=max(1, int(lookback_days)))
    return start_dt, end_dt


def cache_path_for_symbol(cache_root: str | Path, symbol: str, base_level: str = "5M") -> Path:
    normalized = normalize_cn_symbol(symbol)
    safe_symbol = normalized.replace(".", "_") if normalized else str(symbol).replace(".", "_")
    return Path(cache_root) / str(base_level).upper() / f"{safe_symbol}.json"


def load_cached_klines(cache_root: str | Path, symbol: str, base_level: str = "5M", *, bar_time_semantics: str = "end", market: str = "cn_sh_sz") -> list[dict[str, Any]]:
    path = cache_path_for_symbol(cache_root, symbol, base_level)
    if not path.exists():
        return []
    try:
        payload = decode_cache_payload_bytes(path.read_bytes())
    except KlineValidationError:
        raise
    except OSError as exc:
        raise KlineValidationError(f"cache cannot be read: {path}: {exc}") from exc
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    parsed = [dict(item) for item in rows if isinstance(item, Mapping)]
    # Existing valid caches continue to load unchanged; malformed files fail
    # closed instead of being silently consumed by the scanner.
    metadata = payload if isinstance(payload, Mapping) else {}
    semantics = str(metadata.get("bar_time_semantics") or bar_time_semantics)
    cache_market = str(metadata.get("market") or market)
    return KlineBatch(validate_kline_rows(parsed, base_level=base_level,
        bar_time_semantics=semantics, market=cache_market), metadata.get("data_provenance"))


def write_cached_klines(
    cache_root: str | Path,
    symbol: str,
    rows: list[Mapping[str, Any]],
    *,
    base_level: str = "5M",
    bar_time_semantics: str = "end",
    market: str = "cn_sh_sz",
) -> Path:
    path = cache_path_for_symbol(cache_root, symbol, base_level)
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized_rows = normalize_kline_rows(rows, strict=True, base_level=base_level, bar_time_semantics=bar_time_semantics, market=market)
    payload = {
        "symbol": normalize_cn_symbol(symbol) or str(symbol),
        "base_level": str(base_level).upper(),
        "bar_time_semantics": str(bar_time_semantics or "end").lower(),
        "market": str(market or "cn_sh_sz"),
        "data_provenance": dict(getattr(rows, "provenance", {}) or {}),
        "row_count": int(len(normalized_rows)),
        "actual_range": {
            "start": str(normalized_rows[0].get("time") if normalized_rows else ""),
            "end": str(normalized_rows[-1].get("time") if normalized_rows else ""),
        },
        "rows": normalized_rows,
    }
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    try:
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        pass
    return path


def normalize_kline_rows(
    rows: list[Mapping[str, Any]],
    *,
    strict: bool = False,
    base_level: str = "5M",
    bar_time_semantics: str = "end",
    market: str = "cn_sh_sz",
) -> list[dict[str, Any]]:
    if strict:
        return validate_kline_rows(rows, base_level=base_level, bar_time_semantics=bar_time_semantics, market=market)
    by_time: dict[str, dict[str, Any]] = {}
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        dt = parse_datetime(raw.get("time") or raw.get("datetime") or raw.get("date"))
        if dt is None:
            continue
        try:
            values = {
                "open": float(raw.get("open", 0.0) or 0.0),
                "high": float(raw.get("high", 0.0) or 0.0),
                "low": float(raw.get("low", 0.0) or 0.0),
                "close": float(raw.get("close", 0.0) or 0.0),
                "volume": float(raw.get("volume", 0.0) or 0.0),
            }
        except (TypeError, ValueError):
            continue
        key = dt.strftime("%Y-%m-%d %H:%M:%S")
        normalized = {"time": key, **values, "symbol": str(raw.get("symbol") or "")}
        # Preserve the normalized close timestamp when a validated cache row
        # already carries it.  Trimming must not silently discard the
        # open-vs-end semantic used by the session-close gate.
        closed_at = parse_datetime(raw.get("closed_at"))
        if closed_at is not None:
            normalized["closed_at"] = closed_at.strftime("%Y-%m-%d %H:%M:%S")
        by_time[key] = normalized
    return [by_time[key] for key in sorted(by_time)]


def trim_lookback_rows(
    rows: list[Mapping[str, Any]],
    *,
    start_dt: datetime,
    end_dt_exclusive: datetime,
) -> list[dict[str, Any]]:
    normalized = normalize_kline_rows(rows)
    trimmed: list[dict[str, Any]] = []
    for row in normalized:
        dt = parse_datetime(row.get("time"))
        if dt is None:
            continue
        if start_dt <= dt < end_dt_exclusive:
            trimmed.append(row)
    return KlineBatch(trimmed, getattr(rows, "provenance", {}))


def combine_kline_batches(cached, fetched, *, start_dt: datetime, end_dt_exclusive: datetime,
                          require_source_binding: bool = False) -> KlineBatch:
    old = dict(getattr(cached, "provenance", {}) or {})
    new = dict(getattr(fetched, "provenance", {}) or {})
    require_source_binding = require_source_binding or bool(old.get("provider"))
    keys = ("provider", "price_adjustment", "volume_unit", "bar_time_semantics")
    same_source = bool(old.get("provider")) and all(old.get(key) == new.get(key) for key in keys)
    if require_source_binding and (not same_source or new.get("whole_range_replacement")):
        requested = new.get("requested_range") or {}
        requested_start = parse_datetime(requested.get("start"))
        requested_end = parse_datetime(requested.get("end_exclusive"))
        if requested_start is None or requested_end is None or requested_start > start_dt or requested_end < end_dt_exclusive:
            raise KlineValidationError("source_switch_requires_full_requested_range")
        cached_in_window = [
            row
            for row in cached
            if (dt := parse_datetime(row.get("time"))) is not None
            and start_dt <= dt < end_dt_exclusive
        ]
        if cached_in_window and (
            not fetched
            or parse_datetime(fetched[0]["time"]) > parse_datetime(cached_in_window[0]["time"])
            or parse_datetime(fetched[-1]["time"]) < parse_datetime(cached_in_window[-1]["time"])
        ):
            raise KlineValidationError("replacement_does_not_cover_cached_range")
        selected = fetched
    else:
        selected = [*cached, *fetched]
    return trim_lookback_rows(KlineBatch(selected, new), start_dt=start_dt, end_dt_exclusive=end_dt_exclusive)


def _fetch_baostock_fallback(*, symbol: str, start_dt: datetime, end_dt_exclusive: datetime,
                             timeout_seconds: int, minimum_rows: int) -> KlineBatch:
    from .baostock_fallback import fetch_baostock_response
    response, evidence_path = fetch_baostock_response(symbol=symbol, start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive, timeout_seconds=timeout_seconds)
    try:
        if response.get("status") != "SUCCEEDED":
            raise failed_response_error(response)
        if response.get("response_adjustflag") != "3":
            raise KlineValidationError("baostock_requires_unadjusted_response")
        fields = response.get("fields") or []
        rows = []
        for raw in response.get("raw_rows") or []:
            if len(raw) != len(fields):
                raise KlineValidationError("baostock_field_count_mismatch")
            row = dict(zip(fields, raw))
            if row.get("code") != symbol or row.get("adjustflag") != "3":
                raise KlineValidationError("baostock_symbol_or_adjustment_mismatch")
            time_text = str(row.get("time") or "")
            if len(time_text) != 17 or not time_text.isdigit():
                raise KlineValidationError("baostock_invalid_minute_timestamp")
            dt = datetime.strptime(time_text, "%Y%m%d%H%M%S%f")
            if dt.strftime("%Y-%m-%d") != row.get("date") or not start_dt <= dt < end_dt_exclusive:
                raise KlineValidationError("baostock_row_outside_requested_range")
            # Both BaoStock and the decoded TDX security-bar volume are shares.
            # Preserve the provider value; converting it to lots corrupts it.
            volume = parse_decimal_exact(row.get("volume"), field="volume")
            rows.append({"symbol": symbol, "time": dt.isoformat(sep=" "),
                **{key: row.get(key) for key in ("open", "high", "low", "close")}, "volume": volume})
        validated = validate_kline_rows(rows, base_level="5M", bar_time_semantics="end", market="cn_sh_sz")
        target_date = (end_dt_exclusive - timedelta(days=1)).strftime("%Y-%m-%d")
        if not validated or validated[-1]["time"] != f"{target_date} 15:00:00":
            raise BaoStockSessionNotUpdatedError(
                "baostock_requested_session_not_closed_or_updated"
            )
        if len(validated) < max(800, int(minimum_rows)):
            raise KlineValidationError(f"baostock_kline_count_below_{max(800, int(minimum_rows))}: {len(validated)}")
        return KlineBatch(validated, {"provider": "baostock", "price_adjustment": "unadjusted",
            "provider_adjustflag": "3", "volume_unit": "shares", "provider_volume_unit": "shares",
            "bar_time_semantics": "end", "whole_range_replacement": True,
            "requested_range": {"start": start_dt.isoformat(), "end_exclusive": end_dt_exclusive.isoformat()},
            "evidence_path": str(evidence_path), "raw_sha256": response.get("raw_sha256")})
    except Exception as exc:
        typed_failures = (
            BaoStockResponseError,
            BaoStockSessionNotUpdatedError,
            BaoStockTransportError,
            KlineValidationError,
        )
        failure = exc if isinstance(exc, typed_failures) else KlineValidationError(str(exc))
        failure.failure_context = {**dict(getattr(failure, "failure_context", {}) or {}),
            "fallback_provider": "baostock", "evidence_path": str(evidence_path),
            "fallback_error_code": str(getattr(failure, "baostock_error_code", "") or ""),
            "fallback_error_stage": str(getattr(failure, "baostock_error_stage", "") or "")}
        raise failure


def fetch_symbol_klines(
    *,
    symbol: str,
    base_level: str = "5M",
    start_dt: datetime,
    end_dt_exclusive: datetime,
    data_source: str = "tdx",
    max_retry: int = 3,
    max_bars: int = 20000,
    bar_time_semantics: str = "end",
    market: str = "cn_sh_sz",
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    evidence_sink: Callable[[Mapping[str, Any]], None] | None = None,
    fallback_data_source: str = "",
    fallback_start_dt: datetime | None = None,
    fallback_timeout_seconds: int = 45,
    fallback_min_rows: int = 800,
) -> list[dict[str, Any]]:
    normalized_symbol = normalize_cn_symbol(symbol)
    if not normalized_symbol:
        raise RuntimeError(f"invalid沪深symbol: {symbol}")
    if fetcher is not None:
        rows = fetcher(
            symbol=normalized_symbol,
            base_level=str(base_level).upper(),
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
        )
    else:
        try:
            rows = fetch_klines_from_source(
                data_source=str(data_source),
                symbol=normalized_symbol,
                base_level=str(base_level).upper(),
                start_dt=start_dt,
                end_dt_exclusive=end_dt_exclusive,
                market="cn",
                instrument="stock",
                max_retry=int(max_retry),
                max_bars=int(max_bars),
                evidence_sink=evidence_sink,
                retry_invalid_5m_end=(
                    str(base_level).upper() == "5M"
                    and str(bar_time_semantics).strip().lower() == "end"
                    and str(market).strip().lower() in {"cn", "cn_sh_sz", "sh_sz"}
                ),
            )
        except Exception as primary_error:
            recovery = dict(getattr(primary_error, "failure_context", {}) or {}).get("endpoint_recovery") or {}
            exhausted = isinstance(primary_error, (TdxTransportError, TdxNoDataError)) or (
                isinstance(primary_error, KlineValidationError) and recovery.get("exhausted") is True)
            if not (str(fallback_data_source).lower() == "baostock" and str(data_source).lower() == "tdx"
                    and str(base_level).upper() == "5M" and str(bar_time_semantics).lower() == "end"
                    and str(market).lower() in {"cn", "cn_sh_sz", "sh_sz"} and exhausted):
                raise
            try:
                replacement = _fetch_baostock_fallback(symbol=normalized_symbol,
                    start_dt=fallback_start_dt or start_dt, end_dt_exclusive=end_dt_exclusive,
                    timeout_seconds=fallback_timeout_seconds, minimum_rows=fallback_min_rows)
            except Exception as fallback_error:
                message = f"tdx_and_baostock_failed: {fallback_error}"
                if isinstance(fallback_error, BaoStockTransportError):
                    failure = BaoStockTransportError(message)
                elif isinstance(fallback_error, BaoStockSessionNotUpdatedError):
                    failure = BaoStockSessionNotUpdatedError(message)
                elif isinstance(fallback_error, BaoStockResponseError):
                    failure = BaoStockResponseError(message)
                else:
                    failure = KlineValidationError(message)
                failure.failure_context = {"primary_error": str(primary_error),
                    "primary_failure_context": dict(getattr(primary_error, "failure_context", {}) or {}),
                    "fallback_error": str(fallback_error),
                    "fallback_failure_context": dict(getattr(fallback_error, "failure_context", {}) or {})}
                raise failure from fallback_error
            replacement.provenance["primary_error"] = str(primary_error)
            replacement.provenance["primary_failure_context"] = dict(getattr(primary_error, "failure_context", {}) or {})
            return replacement
    # Provider output is part of the trust boundary.  Validate before any
    # dedup/sort normalization so duplicate or out-of-order bars cannot be
    # hidden and later merged into a cache.
    validated = validate_kline_rows(
        list(rows or []),
        base_level=base_level,
        bar_time_semantics=bar_time_semantics,
        market=market,
    )
    provenance = {} if fetcher is not None else {"provider": str(data_source).lower(),
        "price_adjustment": "unadjusted" if str(data_source).lower() == "tdx" else "unspecified",
        "volume_unit": "shares" if str(data_source).lower() == "tdx" else "unspecified",
        "bar_time_semantics": str(bar_time_semantics).lower(),
        "requested_range": {"start": start_dt.isoformat(), "end_exclusive": end_dt_exclusive.isoformat()}}
    return KlineBatch(validated, provenance)


def load_or_fetch_symbol_klines(
    *,
    symbol: str,
    cache_root: str | Path,
    base_level: str = "5M",
    start_dt: datetime,
    end_dt_exclusive: datetime,
    data_source: str = "tdx",
    max_retry: int = 3,
    max_bars: int = 20000,
    refresh: bool = True,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    min_rows_for_cache: int = 0,
    bar_time_semantics: str = "end",
    market: str = "cn_sh_sz",
    fallback_data_source: str = "",
    fallback_timeout_seconds: int = 45,
) -> list[dict[str, Any]]:
    cache_invalid_error: KlineValidationError | None = None
    try:
        cached = load_cached_klines(
            cache_root,
            symbol,
            base_level,
            bar_time_semantics=bar_time_semantics,
            market=market,
        )
    except KlineValidationError as exc:
        # Offline mode is fail-closed.  Refresh mode may repair a bad cache,
        # but must not use even one row from it as a merge source.
        if not refresh:
            raise
        cache_invalid_error = exc
        cached = []
    cached_trimmed = trim_lookback_rows(cached, start_dt=start_dt, end_dt_exclusive=end_dt_exclusive)
    if not refresh and cached_trimmed:
        return cached_trimmed
    cached_provenance = dict(getattr(cached_trimmed, "provenance", {}) or {})
    source_replacement_required = fetcher is None and bool(cached_trimmed) and (
        cached_provenance.get("provider") != str(data_source).strip().lower()
        or (str(data_source).strip().lower() == "tdx" and (
            cached_provenance.get("price_adjustment") != "unadjusted"
            or cached_provenance.get("volume_unit") != "shares"
            or cached_provenance.get("bar_time_semantics") != str(bar_time_semantics).lower())))

    min_rows = max(0, int(min_rows_for_cache))
    fetched: list[dict[str, Any]] = []
    last_error: Exception | None = None
    attempts = 2 if min_rows > 0 else 1
    if (fetcher is None and str(data_source).strip().lower() == "tdx"
            and str(base_level).upper() == "5M"
            and str(bar_time_semantics).strip().lower() == "end"
            and str(market).strip().lower() in {"cn", "cn_sh_sz", "sh_sz"}):
        # TDX already owns the bounded whole-batch retry budget. A short
        # replacement must not reset it or revisit a rejected endpoint.
        attempts = 1
    for _ in range(attempts):
        try:
            fetched = fetch_symbol_klines(
                symbol=symbol,
                base_level=base_level,
                start_dt=start_dt,
                end_dt_exclusive=end_dt_exclusive,
                data_source=data_source,
                max_retry=max_retry,
                max_bars=max_bars,
                bar_time_semantics=bar_time_semantics,
                market=market,
                fetcher=fetcher,
                fallback_data_source=fallback_data_source,
                fallback_start_dt=start_dt,
                fallback_timeout_seconds=fallback_timeout_seconds,
                fallback_min_rows=max(800, min_rows),
            )
        except KlineValidationError as exc:
            # A deterministic provider/schema violation is never repaired by
            # merging with an older cache.  Keep the original file untouched.
            last_error = exc
            fetched = []
            break
        except Exception as exc:
            last_error = exc
            fetched = []
        if len(fetched) >= min_rows:
            break
    if not fetched:
        if source_replacement_required:
            if last_error is not None:
                raise last_error
            raise KlineValidationError("source_replacement_returned_no_rows")
        if isinstance(last_error, KlineValidationError):
            # Exhausted strict provider validation cannot become a successful
            # stale-cache fallback, even when an older valid file exists.
            raise last_error
        if cache_invalid_error is not None:
            if last_error is not None:
                raise last_error
            raise cache_invalid_error
        if cached_trimmed:
            return cached_trimmed
        if last_error is not None:
            raise last_error
        raise RuntimeError(f"no_kline_rows_fetched: {symbol}")
    # A malformed cache has no trusted fallback.  A provider response that
    # does not satisfy the caller's minimum coverage is therefore a failed
    # repair, not a partial cache that may be promoted.  Keep the original
    # invalid file untouched so the next run can retry deterministically.
    if cache_invalid_error is not None and min_rows > 0 and len(fetched) < min_rows:
        raise RuntimeError(
            f"insufficient_kline_rows_for_cache_repair: {symbol}; "
            f"got={len(fetched)}; required={min_rows}"
        )
    if (
        cache_invalid_error is None
        and min_rows > 0
        and len(fetched) < min_rows
        and len(cached_trimmed) >= min_rows
    ):
        if source_replacement_required:
            raise KlineValidationError("source_replacement_below_minimum_rows")
        return cached_trimmed
    merged = combine_kline_batches([] if cache_invalid_error is not None else cached_trimmed, fetched,
        start_dt=start_dt, end_dt_exclusive=end_dt_exclusive,
        require_source_binding=fetcher is None)
    write_cached_klines(cache_root, symbol, merged, base_level=base_level, bar_time_semantics=bar_time_semantics, market=market)
    return merged


__all__ = ["KlineValidationError", "cache_path_for_symbol", "fetch_symbol_klines", "load_cached_klines", "load_or_fetch_symbol_klines", "normalize_kline_rows", "parse_datetime", "resolve_scan_dates", "trim_lookback_rows", "validate_kline_rows", "write_cached_klines"]
