from __future__ import annotations

import json
import math
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping

from chan_recursive_engine.io.data_sources import fetch_klines_from_source, parse_decimal_exact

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
            raise KlineValidationError(f"invalid 5M Shanghai/Shenzhen session end: {dt}")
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
    return validate_kline_rows(parsed, base_level=base_level, bar_time_semantics=semantics, market=cache_market)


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
    return trimmed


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
        )
    # Provider output is part of the trust boundary.  Validate before any
    # dedup/sort normalization so duplicate or out-of-order bars cannot be
    # hidden and later merged into a cache.
    return validate_kline_rows(
        list(rows or []),
        base_level=base_level,
        bar_time_semantics=bar_time_semantics,
        market=market,
    )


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

    min_rows = max(0, int(min_rows_for_cache))
    fetched: list[dict[str, Any]] = []
    last_error: Exception | None = None
    attempts = 2 if min_rows > 0 else 1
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
        return cached_trimmed
    merge_source = fetched if cache_invalid_error is not None else [*cached_trimmed, *fetched]
    merged = trim_lookback_rows(
        merge_source,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
    )
    write_cached_klines(cache_root, symbol, merged, base_level=base_level, bar_time_semantics=bar_time_semantics, market=market)
    return merged


__all__ = ["KlineValidationError", "cache_path_for_symbol", "fetch_symbol_klines", "load_cached_klines", "load_or_fetch_symbol_klines", "normalize_kline_rows", "parse_datetime", "resolve_scan_dates", "trim_lookback_rows", "validate_kline_rows", "write_cached_klines"]
