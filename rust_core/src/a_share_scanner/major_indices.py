"""A-share major-index 1-minute official structure daily report.

This module is deliberately a thin report lane over the V8 official chain:
TDX ``instrument=index`` -> closed bars -> Rust L0 -> official same-level
L0-L4 -> official BSP.  It does not normalize index symbols as stocks and it
does not expose retired legacy buy-point rules.
"""

from __future__ import annotations

import html
import json
import os
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from a_share_scanner.production_runtime import (
    RunLock,
    TradingCalendar,
    now_shanghai,
    validate_artifacts,
)
from chan_recursive_engine.a_share.kline_cache import parse_datetime, validate_kline_rows
from chan_recursive_engine.io.data_sources import fetch_klines_from_source

from .scanner import analyze_official_snapshot


SHANGHAI = ZoneInfo("Asia/Shanghai")
BASE_LEVEL = "1M"
INDEX_SPECS: tuple[dict[str, str], ...] = (
    {"symbol": "sh.000001", "name": "上证指数", "exchange": "SH", "code": "000001"},
    {"symbol": "sz.399001", "name": "深证成指", "exchange": "SZ", "code": "399001"},
    {"symbol": "sz.399006", "name": "创业板指", "exchange": "SZ", "code": "399006"},
    {"symbol": "sh.000688", "name": "科创50", "exchange": "SH", "code": "000688"},
    {"symbol": "sh.000300", "name": "沪深300", "exchange": "SH", "code": "000300"},
    {"symbol": "sh.000905", "name": "中证500", "exchange": "SH", "code": "000905"},
    {"symbol": "sh.000852", "name": "中证1000", "exchange": "SH", "code": "000852"},
    {"symbol": "sh.000016", "name": "上证50", "exchange": "SH", "code": "000016"},
)
INDEX_SYMBOLS = tuple(item["symbol"] for item in INDEX_SPECS)
INDEX_NAMES = {item["symbol"]: item["name"] for item in INDEX_SPECS}
BSP_CODES = ("1B", "2B", "3B", "1S", "2S", "3S")
LEVELS = ("L0", "L1", "L2", "L3", "L4")
LEVEL_COLORS = {"L0": "#c0392b", "L1": "#2471a3", "L2": "#229954", "L3": "#d68910", "L4": "#7d3c98"}
SESSION_CLOSE = time(15, 0)
RUN_ID_PATTERN = re.compile(r"^major_indices_(?P<date>\d{4}-\d{2}-\d{2})_(?P<stamp>\d{8}T\d{6})_(?P<nonce>[0-9a-f]+)$")
CONFIRMED_DIRECTION_VALUES = frozenset({"UP", "DOWN", "BUY", "SELL", "多", "空", "向上", "向下"})
# TDX occasionally emits one OHLC boundary one tick away from the other
# fields because the provider/parser keeps more precision than the displayed
# index quote.  This is deliberately narrow: only a *single* boundary field
# may be clamped, and both absolute and relative limits must pass.  Anything
# larger (or ambiguous) remains fail-closed in ``validate_kline_rows``.
OHLC_BOUNDARY_ABS_EPSILON = 0.0100005
OHLC_BOUNDARY_REL_EPSILON = 5e-6


class MajorIndexError(RuntimeError):
    """A deterministic failure in the index report lane."""


class IndexDataError(MajorIndexError):
    """Index data/cache failed its trust-boundary contract."""


def _atomic_write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)
    return path


def _atomic_write_json(path: Path, value: Any) -> Path:
    return _atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _atomic_write_bytes(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, path)
    return path


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result and abs(result) != float("inf") else default


def _date(value: Any) -> date:
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise MajorIndexError(f"invalid trade date: {value}") from exc


def _datetime(value: Any) -> datetime | None:
    return parse_datetime(value)


def _local_naive(value: datetime) -> datetime:
    """Normalize a boundary to the calendar's naive Shanghai clock."""
    if value.tzinfo is not None:
        value = value.astimezone(SHANGHAI).replace(tzinfo=None)
    return value


def _plot_datetime(value: Any) -> datetime | None:
    """Return an aware Shanghai datetime for matplotlib's date axis.

    ``parse_datetime`` intentionally returns a naive Shanghai wall-clock
    value.  Passing that value to a UTC-naive matplotlib axis and then adding
    ``DateFormatter(tz=Shanghai)`` shifts the visible time by +8 hours.  The
    plotting lane therefore makes the timezone explicit exactly once.
    """
    parsed = _datetime(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(SHANGHAI)


def _closed_window_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    symbol: str = "",
) -> list[dict[str, Any]]:
    start = _local_naive(start_dt)
    end = _local_naive(end_dt_exclusive)
    clipped: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise IndexDataError(
                f"CORRUPT_ROW: {symbol or 'unknown'}: row_index={row_index}: expected_mapping"
            )
        parsed = _datetime(row.get("time") or row.get("datetime") or row.get("date"))
        if parsed is None:
            raise IndexDataError("invalid_index_kline_time")
        if start <= parsed < end:
            clipped.append(dict(row))
    if not clipped:
        raise IndexDataError("index_kline_window_empty")
    return clipped


def _calendar_session_close(cfg: Mapping[str, Any]) -> time:
    value = str(cfg.get("session_close_min_time") or "15:00:00")
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise MajorIndexError(f"invalid session_close_min_time: {value}") from exc


def resolve_major_index_trade_date(
    calendar: TradingCalendar,
    requested: str | date | None = None,
    *,
    now: datetime | None = None,
    session_close: time = SESSION_CLOSE,
) -> tuple[str, str]:
    """Resolve an omitted date to the latest closed OPEN trading day.

    Explicit dates are fail-closed when they are in the future or are today's
    still-open session.  The returned reason is persisted in the run manifest
    so a report can distinguish an explicit request from automatic resolution.
    """
    current = now or now_shanghai()
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    current = current.astimezone(SHANGHAI)
    today = current.date()
    if requested not in (None, ""):
        target = _date(requested)
        if target > today:
            raise MajorIndexError(f"trade_date_in_future: {target.isoformat()}")
        status = calendar.status(target)
        if status == "UNKNOWN":
            raise MajorIndexError(f"calendar_unknown_fail_closed: {target.isoformat()}")
        if status == "OPEN" and target == today and current.time().replace(tzinfo=None) < session_close:
            raise MajorIndexError(f"trade_date_session_not_closed: {target.isoformat()}")
        return target.isoformat(), "explicit"

    candidate = today
    # A complete annual A-share calendar should find a prior open date quickly;
    # bounded search prevents an accidental infinite loop on a corrupt file.
    for _ in range(370):
        status = calendar.status(candidate)
        if status == "OPEN":
            if candidate < today or current.time().replace(tzinfo=None) >= session_close:
                return candidate.isoformat(), "latest_closed_open"
        elif status == "UNKNOWN":
            raise MajorIndexError(f"calendar_unknown_fail_closed: {candidate.isoformat()}")
        candidate -= timedelta(days=1)
    raise MajorIndexError("no_recent_closed_open_trade_date")


def _index_spec(symbol: str) -> dict[str, str]:
    text = str(symbol or "").strip().lower()
    for spec in INDEX_SPECS:
        if spec["symbol"] == text:
            return dict(spec)
    raise MajorIndexError(f"unsupported major index symbol: {symbol}")


def validate_index_universe(specs: Sequence[Mapping[str, Any]] | None = None) -> tuple[dict[str, str], ...]:
    """Validate the fixed eight-index contract without a stock normalizer."""
    rows = tuple(dict(item) for item in (specs or INDEX_SPECS))
    symbols = tuple(str(item.get("symbol") or "").strip().lower() for item in rows)
    if symbols != INDEX_SYMBOLS:
        raise MajorIndexError(f"major index universe must be exactly {INDEX_SYMBOLS!r}")
    for item in rows:
        symbol = item["symbol"]
        if not symbol.startswith(("sh.", "sz.")) or len(symbol.split(".", 1)[1]) != 6:
            raise MajorIndexError(f"invalid major index symbol: {symbol}")
        if str(item.get("instrument") or "index").lower() != "index":
            raise MajorIndexError(f"major index instrument must be index: {symbol}")
    return tuple({**dict(spec), "instrument": "index", "base_level": BASE_LEVEL} for spec in rows)


def index_cache_path(cache_root: str | Path, symbol: str, base_level: str = BASE_LEVEL) -> Path:
    """Return an index-specific cache path; no stock normalize gate is used."""
    _index_spec(symbol)
    safe = str(symbol).strip().lower().replace(".", "_")
    return Path(cache_root) / str(base_level).upper() / f"{safe}.json"


def _repair_index_ohlc_boundaries(
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    audit_sink: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Repair only a strictly bounded one-field OHLC boundary epsilon.

    The source contract remains strict.  This helper exists for the known TDX
    representation artifact where ``low`` (or ``high``) differs from the
    open/close boundary by one displayed tick.  It never repairs malformed,
    non-finite, or two-sided relationships; those rows are passed through and
    rejected by ``validate_kline_rows`` below.
    """
    repaired: list[dict[str, Any]] = []
    for index, raw in enumerate(rows):
        if not isinstance(raw, Mapping):
            raise IndexDataError(
                f"CORRUPT_ROW: {symbol}: row_index={index}: expected_mapping"
            )
        item = dict(raw)
        try:
            opened = float(item.get("open"))
            high = float(item.get("high"))
            low = float(item.get("low"))
            close = float(item.get("close"))
        except (TypeError, ValueError):
            repaired.append(item)
            continue
        values = (opened, high, low, close)
        if any(value != value or abs(value) == float("inf") for value in values):
            repaired.append(item)
            continue
        lower_bound = min(opened, close)
        upper_bound = max(opened, close)
        low_violation = max(0.0, low - lower_bound)
        high_violation = max(0.0, upper_bound - high)
        if (low_violation > 0.0) == (high_violation > 0.0):
            # No violation, or both sides violate: do not guess which source
            # field is authoritative.
            repaired.append(item)
            continue
        field = "low" if low_violation > 0.0 else "high"
        violation = low_violation if field == "low" else high_violation
        scale = max(abs(opened), abs(high), abs(low), abs(close), 1.0)
        relative = violation / scale
        if violation > OHLC_BOUNDARY_ABS_EPSILON or relative > OHLC_BOUNDARY_REL_EPSILON:
            repaired.append(item)
            continue
        adjusted = lower_bound if field == "low" else upper_bound
        # Make sure the inferred clamp itself restores the full relationship;
        # otherwise this was not a one-field boundary artifact.
        candidate_low = adjusted if field == "low" else low
        candidate_high = high if field == "low" else adjusted
        if candidate_low > min(opened, close) or candidate_high < max(opened, close) or candidate_low > candidate_high:
            repaired.append(item)
            continue
        original = float(item[field])
        item[field] = adjusted
        if audit_sink is not None:
            parsed_time = item.get("time") or item.get("datetime") or item.get("date")
            audit_sink.append(
                {
                    "symbol": str(symbol).lower(),
                    "row_index": index,
                    "time": str(parsed_time or ""),
                    "field": field,
                    "original": original,
                    "adjusted_to": adjusted,
                    "absolute_violation": violation,
                    "relative_violation": relative,
                    "reason": "single_field_ohlc_boundary_epsilon",
                }
            )
        repaired.append(item)
    return repaired


def _normalize_index_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    bar_time_semantics: str,
    normalization_audit: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    try:
        for row_index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise IndexDataError(
                    f"CORRUPT_ROW: {symbol}: row_index={row_index}: expected_mapping"
                )
        repaired_rows = _repair_index_ohlc_boundaries(rows, symbol=symbol, audit_sink=normalization_audit)
        validated = validate_kline_rows(
            [dict(row) for row in repaired_rows],
            base_level=BASE_LEVEL,
            bar_time_semantics=bar_time_semantics,
            # 1M is not subject to the stock 5M session-grid validator.
            market="cn",
        )
    except Exception as exc:
        raise IndexDataError(f"invalid_index_kline: {symbol}: {exc}") from exc
    if not validated:
        raise IndexDataError(f"no_index_kline_rows: {symbol}")
    normalized: list[dict[str, Any]] = []
    for row in validated:
        item = dict(row)
        item["symbol"] = str(symbol)
        normalized.append(item)
    return normalized


def _audit_record_key(record: Mapping[str, Any], *, default_symbol: str = "") -> tuple[str, str, str]:
    symbol = str(record.get("symbol") or default_symbol).strip().lower()
    raw_time = record.get("time") or record.get("datetime") or record.get("date") or ""
    parsed = _datetime(raw_time)
    timestamp = parsed.strftime("%Y-%m-%d %H:%M:%S") if parsed is not None else str(raw_time).strip()
    field = str(record.get("field") or "").strip().lower()
    return symbol, timestamp, field


def _merge_normalization_audit(
    *groups: Sequence[Mapping[str, Any]],
    symbol: str,
) -> list[dict[str, Any]]:
    """Union historical and newly observed repair records without erasing history.

    Cache refreshes often re-read a row that was already repaired.  A later
    fetch with no audit entry must never replace that historical evidence with
    an empty list, so the first record for each ``(symbol,time,field)`` key is
    retained deterministically.
    """
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for group in groups:
        for record in group or ():
            if not isinstance(record, Mapping):
                continue
            item = dict(record)
            key = _audit_record_key(item, default_symbol=symbol)
            if not key[0]:
                item["symbol"] = str(symbol).lower()
                key = _audit_record_key(item, default_symbol=symbol)
            if key not in merged:
                merged[key] = item
    return [merged[key] for key in sorted(merged)]


def _audit_for_window(
    audit: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
) -> list[dict[str, Any]]:
    start = _local_naive(start_dt)
    end = _local_naive(end_dt_exclusive)
    selected: list[dict[str, Any]] = []
    for record in audit or ():
        if not isinstance(record, Mapping):
            continue
        item = dict(record)
        item.setdefault("symbol", str(symbol).lower())
        if str(item.get("symbol") or "").lower() != str(symbol).lower():
            continue
        parsed = _datetime(item.get("time") or item.get("datetime") or item.get("date"))
        if parsed is not None and start <= parsed < end:
            selected.append(item)
    return _merge_normalization_audit(selected, symbol=symbol)


def _read_index_cache(
    path: Path,
    *,
    symbol: str,
    bar_time_semantics: str,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    if not path.is_file():
        return [], {}, []
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise IndexDataError(f"invalid_index_cache: {path}") from exc
    rows = payload.get("rows") if isinstance(payload, Mapping) else payload
    if not isinstance(rows, list):
        raise IndexDataError(f"invalid_index_cache_rows: {path}")
    cached_symbol = str(payload.get("symbol") or symbol).lower() if isinstance(payload, Mapping) else symbol
    if cached_symbol != str(symbol).lower():
        raise IndexDataError(f"index_cache_symbol_mismatch: {path}")
    cached_audit: list[dict[str, Any]] = []
    cache_repair_audit: list[dict[str, Any]] = []
    if isinstance(payload, Mapping) and isinstance(payload.get("normalization_audit"), list):
        cached_audit = [dict(item) for item in payload["normalization_audit"] if isinstance(item, Mapping)]
    normalized = _normalize_index_rows(
        rows,
        symbol=symbol,
        bar_time_semantics=bar_time_semantics,
        normalization_audit=cache_repair_audit,
    )
    audit = _merge_normalization_audit(cached_audit, cache_repair_audit, symbol=symbol)
    policy = dict(payload.get("normalization_policy") or {}) if isinstance(payload, Mapping) and isinstance(payload.get("normalization_policy"), Mapping) else {}
    return normalized, policy, audit


def _write_index_cache(
    path: Path,
    *,
    symbol: str,
    rows: Sequence[Mapping[str, Any]],
    bar_time_semantics: str,
    normalization_audit: Sequence[Mapping[str, Any]] = (),
) -> Path:
    normalized = _normalize_index_rows(rows, symbol=symbol, bar_time_semantics=bar_time_semantics)
    audit = [dict(item) for item in normalization_audit if isinstance(item, Mapping)]
    return _atomic_write_json(
        path,
        {
            "schema_version": "a_share_major_index_1m_cache_v1",
            "symbol": str(symbol).lower(),
            "instrument": "index",
            "base_level": BASE_LEVEL,
            "market": "cn",
            "bar_time_semantics": str(bar_time_semantics).lower(),
            "row_count": len(normalized),
            "actual_range": {"start": normalized[0]["time"], "end": normalized[-1]["time"]},
            "normalization_audit": audit,
            "normalization_count": len(audit),
            "normalization_policy": {
                "mode": "single_field_ohlc_boundary_epsilon_only",
                "absolute_epsilon": OHLC_BOUNDARY_ABS_EPSILON,
                "relative_epsilon": OHLC_BOUNDARY_REL_EPSILON,
            },
            "rows": normalized,
        },
    )


def fetch_index_klines(
    *,
    symbol: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    data_source: str = "tdx",
    max_retry: int = 3,
    max_bars: int = 120_000,
    bar_time_semantics: str = "end",
    fetcher: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    normalization_audit: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch 1M bars through the official provider with ``instrument=index``."""
    _index_spec(symbol)
    if fetcher is not None:
        try:
            rows = fetcher(
                symbol=str(symbol).lower(),
                base_level=BASE_LEVEL,
                start_dt=start_dt,
                end_dt_exclusive=end_dt_exclusive,
                market="cn",
                instrument="index",
            )
        except TypeError as exc:
            # Narrow fixture fetchers may only accept the four core arguments;
            # the production path below always carries the index instrument.
            if "unexpected keyword" not in str(exc) and "instrument" not in str(exc):
                raise
            rows = fetcher(symbol=str(symbol).lower(), base_level=BASE_LEVEL, start_dt=start_dt, end_dt_exclusive=end_dt_exclusive)
    else:
        rows = fetch_klines_from_source(
            data_source=str(data_source),
            symbol=str(symbol).lower(),
            base_level=BASE_LEVEL,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            market="cn",
            instrument="index",
            max_retry=max(1, int(max_retry)),
            max_bars=max(800, int(max_bars)),
        )
    return _normalize_index_rows(
        list(rows or []),
        symbol=str(symbol).lower(),
        bar_time_semantics=bar_time_semantics,
        normalization_audit=normalization_audit,
    )


def _merge_rows(*groups: Sequence[Mapping[str, Any]], symbol: str, bar_time_semantics: str) -> list[dict[str, Any]]:
    by_time: dict[str, dict[str, Any]] = {}
    for group_index, group in enumerate(groups):
        for row_index, row in enumerate(group):
            if not isinstance(row, Mapping):
                raise IndexDataError(
                    f"CORRUPT_ROW: {symbol}: row_index={row_index}: expected_mapping"
                )
            dt = _datetime(row.get("time") or row.get("datetime") or row.get("date"))
            if dt is None:
                raise IndexDataError(f"invalid_index_kline_time: {symbol}: row_index={row_index}")
            by_time[dt.strftime("%Y-%m-%d %H:%M:%S")] = dict(row)
    return _normalize_index_rows([by_time[key] for key in sorted(by_time)], symbol=symbol, bar_time_semantics=bar_time_semantics) if by_time else []


def load_or_fetch_index_klines(
    *,
    symbol: str,
    cache_root: str | Path,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    refresh: bool = True,
    data_source: str = "tdx",
    max_retry: int = 3,
    max_bars: int = 120_000,
    bar_time_semantics: str = "end",
    fetcher: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    normalization_audit: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    path = index_cache_path(cache_root, symbol, BASE_LEVEL)
    cached, _cache_policy, cached_audit = _read_index_cache(path, symbol=str(symbol).lower(), bar_time_semantics=bar_time_semantics)
    if not refresh:
        if not cached:
            raise IndexDataError(f"offline_cache_miss: {symbol}")
        used_audit = _audit_for_window(cached_audit, symbol=str(symbol).lower(), start_dt=start_dt, end_dt_exclusive=end_dt_exclusive)
        if normalization_audit is not None:
            normalization_audit[:] = used_audit
        return _closed_window_rows(cached, start_dt=start_dt, end_dt_exclusive=end_dt_exclusive, symbol=str(symbol).lower())
    fetched_audit: list[dict[str, Any]] = []
    fetched = fetch_index_klines(
        symbol=symbol,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
        data_source=data_source,
        max_retry=max_retry,
        max_bars=max_bars,
        bar_time_semantics=bar_time_semantics,
        fetcher=fetcher,
        normalization_audit=fetched_audit,
    )
    merged = _merge_rows(cached, fetched, symbol=str(symbol).lower(), bar_time_semantics=bar_time_semantics)
    if not merged:
        raise IndexDataError(f"no_index_kline_rows: {symbol}")
    merged_audit = _merge_normalization_audit(cached_audit, fetched_audit, symbol=str(symbol).lower())
    _write_index_cache(
        path,
        symbol=str(symbol).lower(),
        rows=merged,
        bar_time_semantics=bar_time_semantics,
        normalization_audit=merged_audit,
    )
    used_audit = _audit_for_window(merged_audit, symbol=str(symbol).lower(), start_dt=start_dt, end_dt_exclusive=end_dt_exclusive)
    if normalization_audit is not None:
        normalization_audit[:] = used_audit
    return _closed_window_rows(merged, start_dt=start_dt, end_dt_exclusive=end_dt_exclusive, symbol=str(symbol).lower())


def select_closed_index_klines(
    rows: Sequence[Mapping[str, Any]],
    *,
    trade_date: str,
    session_close: str = "15:00:00",
    bar_time_semantics: str = "end",
    symbol: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Select only closed 1M bars and require the requested session close."""
    target = _date(trade_date)
    try:
        close_time = time.fromisoformat(str(session_close))
    except ValueError as exc:
        raise MajorIndexError(f"invalid session_close: {session_close}") from exc
    semantics = str(bar_time_semantics or "end").strip().lower()
    if semantics not in {"end", "open"}:
        raise MajorIndexError(f"unsupported bar_time_semantics: {bar_time_semantics}")
    cutoff = datetime.combine(target, close_time)
    selected: list[dict[str, Any]] = []
    previous: datetime | None = None
    for row_index, raw in enumerate(rows):
        if not isinstance(raw, Mapping):
            row_symbol = str(symbol or "unknown")
            raise IndexDataError(
                f"CORRUPT_ROW: {row_symbol}: row_index={row_index}: expected_mapping"
            )
        opened = _datetime(raw.get("time") or raw.get("datetime") or raw.get("date"))
        if opened is None:
            raise IndexDataError("invalid_index_kline_time")
        if previous is not None and opened <= previous:
            raise IndexDataError("index_kline_time_not_strictly_increasing")
        previous = opened
        closed_at = opened if semantics == "end" else opened + timedelta(minutes=1)
        if closed_at <= cutoff:
            item = dict(raw)
            item["time"] = opened.strftime("%Y-%m-%d %H:%M:%S")
            item["closed_at"] = closed_at.strftime("%Y-%m-%d %H:%M:%S")
            selected.append(item)
    if not selected:
        raise IndexDataError("no_closed_index_klines")
    last = _datetime(selected[-1].get("closed_at") or selected[-1].get("time"))
    if last is None or last.date() != target or last.time() < close_time:
        raise IndexDataError("market_session_not_closed_in_data")
    return selected, selected[-1]["closed_at"]


def _level_rows(structure: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    levels = structure.get("levels") if isinstance(structure, Mapping) else {}
    payload = levels.get(level) if isinstance(levels, Mapping) else {}
    if isinstance(payload, Mapping):
        rows = payload.get("segments") or []
        return [dict(row) for row in rows if isinstance(row, Mapping)]
    return [dict(row) for row in (payload or []) if isinstance(row, Mapping)] if isinstance(payload, Sequence) else []


def _validate_official_analysis(*, symbol: str, analysis: Mapping[str, Any]) -> dict[str, Any]:
    """Enforce the official structure contract before an index counts as OK."""
    if str(analysis.get("official_engine") or "") != "sidepath_same_level":
        raise MajorIndexError(f"official_gate_engine_failed: {symbol}")
    structure = analysis.get("structure_bundle")
    if not isinstance(structure, Mapping):
        raise MajorIndexError(f"official_gate_structure_missing: {symbol}")
    if str(structure.get("official_engine") or "") != "sidepath_same_level":
        raise MajorIndexError(f"official_gate_structure_engine_failed: {symbol}")
    if str(structure.get("schema_version") or "") != "a_share_official_structure_bundle_v1":
        raise MajorIndexError(f"official_gate_schema_failed: {symbol}")
    if str(structure.get("symbol") or "") != str(symbol):
        raise MajorIndexError(f"official_gate_symbol_failed: {symbol}")
    if str(structure.get("base_level") or "").upper() != BASE_LEVEL:
        raise MajorIndexError(f"official_gate_base_level_failed: {symbol}")
    levels = structure.get("levels")
    if not isinstance(levels, Mapping) or any(level not in levels for level in LEVELS):
        raise MajorIndexError(f"official_gate_levels_failed: {symbol}")
    for level in LEVELS:
        payload = levels.get(level)
        if not isinstance(payload, Mapping) or not isinstance(payload.get("segments"), list):
            raise MajorIndexError(f"official_gate_level_payload_failed: {symbol}:{level}")
    validation = structure.get("contract_validation")
    if not isinstance(validation, Mapping) or validation.get("passed") is not True:
        raise MajorIndexError(f"official_gate_contract_failed: {symbol}")
    event_bundle = structure.get("bsp")
    if not isinstance(event_bundle, Mapping) or str(event_bundle.get("status") or "") != "ok":
        raise MajorIndexError(f"official_gate_bsp_failed: {symbol}")
    return dict(structure)


def _centers(structure: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    payload = structure.get("centers_by_level") if isinstance(structure, Mapping) else {}
    if not isinstance(payload, Mapping) or not payload:
        payload = structure.get("centers")
    rows = payload.get(level) if isinstance(payload, Mapping) else []
    return [dict(row) for row in (rows or []) if isinstance(row, Mapping)]


def _center_time_range(structure: Mapping[str, Any], level: str, center: Mapping[str, Any]) -> tuple[Any, Any]:
    """Map official center segment indices to the authoritative segment times."""
    start = center.get("actual_start_time") or center.get("start_time") or center.get("t1")
    end = center.get("actual_end_time") or center.get("end_time") or center.get("t2")
    segments = _level_rows(structure, level)
    by_idx: dict[int, Mapping[str, Any]] = {}
    for segment in segments:
        for key in ("idx", "segment_idx", "id"):
            if segment.get(key) is not None:
                try:
                    by_idx[int(segment[key])] = segment
                except (TypeError, ValueError):
                    pass
    start_idx = center.get("start_seg_idx", center.get("start_index"))
    end_idx = center.get("end_seg_idx", center.get("end_index"))
    segment_indices = center.get("segment_indices") or []
    if start_idx is None and segment_indices:
        start_idx = segment_indices[0]
    if end_idx is None and segment_indices:
        end_idx = segment_indices[-1]
    if start_idx is not None:
        try:
            mapped = by_idx.get(int(start_idx), {}).get("t1")
            if mapped is not None:
                start = mapped
        except (TypeError, ValueError):
            pass
    if end_idx is not None:
        try:
            mapped = by_idx.get(int(end_idx), {}).get("t2")
            if mapped is not None:
                end = mapped
        except (TypeError, ValueError):
            pass
    return start, end or start


def _segment_direction(row: Mapping[str, Any]) -> str:
    return str(row.get("direction") or row.get("dir") or row.get("name") or "").upper()


def _segment_range(row: Mapping[str, Any]) -> tuple[float, float] | None:
    values = [_as_float(row.get(key), float("nan")) for key in ("high", "low", "p1", "p2")]
    values = [value for value in values if value == value]
    if not values:
        return None
    return min(values), max(values)


def _bsp_zones(structure: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    bsp = structure.get("bsp") if isinstance(structure, Mapping) else {}
    zones: dict[str, list[dict[str, Any]]] = {"confirmed": [], "watch": [], "history": []}
    if not isinstance(bsp, Mapping):
        return zones
    for event in bsp.get("events") or []:
        if not isinstance(event, Mapping):
            continue
        code = str(event.get("bsp_code") or event.get("bsp_type") or "").upper()
        if code not in BSP_CODES:
            continue
        row = dict(event)
        row["bsp_code"] = code
        lane = str(event.get("analysis_lane") or "").lower()
        # A daily snapshot has no verified causal outbox.  Current-growth 2B/
        # 2S therefore stay out of every publishable zone; only explicitly
        # historical morphology may appear in the history section.
        if code in {"2B", "2S"} and lane not in {"historical", "historical_morphology", "retrospective_bootstrap"}:
            continue
        bucket = "history" if lane in {"historical", "historical_morphology", "retrospective_bootstrap"} else "confirmed"
        zones[bucket].append(row)
    for event in bsp.get("prospective_tail_setups") or []:
        if not isinstance(event, Mapping):
            continue
        code = str(event.get("bsp_code") or event.get("bsp_type") or "").upper()
        if code in BSP_CODES:
            if code in {"2B", "2S"}:
                continue
            row = dict(event)
            row["bsp_code"] = code
            zones["watch"].append(row)
    return zones


def _center_relative_position(close: float, center: Mapping[str, Any]) -> str:
    zd = _as_float(center.get("zd"), float("nan"))
    zg = _as_float(center.get("zg"), float("nan"))
    if zd != zd or zg != zg or zd > zg:
        return "未知"
    if close > zg:
        return "上方"
    if close < zd:
        return "下方"
    return "内部"


def _center_judgement_details(
    close: float,
    centers: Mapping[str, Any],
    structure: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Choose the temporally newest valid L0/L1 center.

    L1 is not intrinsically newer than L0.  The official bundle's segment
    indices/timestamps are authoritative, so the report compares the actual
    end time resolved by ``_center_time_range`` instead of relying on a fixed
    level priority.  A level-only center payload remains supported for small
    fixtures; when both timestamps are absent the deterministic L0 tie-break is
    used rather than claiming a false temporal ordering.
    """
    candidates: list[dict[str, Any]] = []
    relative_positions: dict[str, str] = {}
    for level in ("L0", "L1"):
        center = centers.get(level) if isinstance(centers, Mapping) else None
        if not isinstance(center, Mapping):
            continue
        zd = _as_float(center.get("zd"), float("nan"))
        zg = _as_float(center.get("zg"), float("nan"))
        if zd != zd or zg != zg or zd > zg:
            relative_positions[level] = "未知"
            continue
        if isinstance(structure, Mapping):
            start_time, end_time = _center_time_range(structure, level, center)
        else:
            start_time = center.get("actual_start_time") or center.get("start_time") or center.get("t1")
            end_time = center.get("actual_end_time") or center.get("end_time") or center.get("t2") or start_time
        end_dt = _datetime(end_time)
        if end_dt is None:
            end_dt = _datetime(start_time)
        position = _center_relative_position(close, center)
        relative_positions[level] = position
        candidates.append(
            {
                "level": level,
                "center": center,
                "zd": zd,
                "zg": zg,
                "start_time": start_time,
                "end_time": end_time,
                "end_dt": end_dt,
                "position": position,
            }
        )
    if not candidates:
        return {
            "judgement": "尚未形成可用中枢，收盘相对中枢位置待首次边界确认",
            "position": "未知",
            "latest_level": None,
            "latest_end_time": None,
            "relative_positions": relative_positions,
        }

    # A missing timestamp is less informative than a timestamped candidate.
    # L0 wins only an exact tie so a same-level fixture remains deterministic.
    latest = max(
        candidates,
        key=lambda item: (
            item["end_dt"] is not None,
            item["end_dt"] or datetime.min,
            item["level"] == "L0",
        ),
    )
    level = str(latest["level"])
    zd, zg, position = latest["zd"], latest["zg"], latest["position"]
    end_text = str(latest.get("end_time") or "")
    suffix = f"，最近中枢={level}（结束 {end_text}）" if end_text else f"，最近中枢={level}"
    if position == "上方":
        judgement = f"收盘位于最近中枢{level}上方（{close:.3f} > ZG {zg:.3f}）{suffix}，走势偏强但需确认延续"
    elif position == "下方":
        judgement = f"收盘位于最近中枢{level}下方（{close:.3f} < ZD {zd:.3f}）{suffix}，走势偏弱但需确认延续"
    elif position == "内部":
        judgement = f"收盘位于最近中枢{level}内部（ZD {zd:.3f} ≤ {close:.3f} ≤ ZG {zg:.3f}）{suffix}，走势偏震荡"
    else:
        judgement = f"最近中枢{level}边界数值不可用，收盘相对位置待确认{suffix}"
    return {
        "judgement": judgement,
        "position": position,
        "latest_level": level,
        "latest_end_time": latest.get("end_time"),
        "relative_positions": relative_positions,
    }


def _close_center_judgement(
    close: float,
    centers: Mapping[str, Any],
    structure: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    details = _center_judgement_details(close, centers, structure)
    return str(details["judgement"]), str(details["position"])


def _trend_judgement(recent_confirmed: Mapping[str, Any], close_position: str, *, uncertain: bool) -> str:
    directions = [str((recent_confirmed.get(level) or {}).get("direction") or "").upper() for level in ("L1", "L2")]
    directions = [value for value in directions if value in CONFIRMED_DIRECTION_VALUES]
    if any(value in {"DOWN", "SELL", "空", "向下"} for value in directions) and not any(value in {"UP", "BUY", "多", "向上"} for value in directions):
        base = "确认层级整体偏空"
    elif any(value in {"UP", "BUY", "多", "向上"} for value in directions) and not any(value in {"DOWN", "SELL", "空", "向下"} for value in directions):
        base = "确认层级整体偏多"
    elif directions:
        base = "确认层级方向分化"
    else:
        base = "确认方向尚未形成"
    position_text = f"，收盘位于中枢{close_position}" if close_position in {"上方", "下方", "内部"} else "，收盘相对中枢位置待首次边界确认"
    return base + position_text + ("；pending/live tail带来不确定性" if uncertain else "")


def summarize_structure(*, spec: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], analysis: Mapping[str, Any]) -> dict[str, Any]:
    structure = analysis.get("structure_bundle") if isinstance(analysis.get("structure_bundle"), Mapping) else analysis
    structure = dict(structure or {})
    level_counts = {}
    pending_levels: dict[str, int] = {}
    for level in LEVELS:
        segments = _level_rows(structure, level)
        level_counts[level] = len(segments)
        pending_levels[level] = sum(
            1
            for row in segments
            if row.get("is_sure") is False or str(row.get("unit_type") or "").lower() == "boundary_pending"
        )
    recent_confirmed: dict[str, dict[str, Any] | None] = {}
    for level in ("L1", "L2"):
        candidates = [row for row in _level_rows(structure, level) if row.get("is_sure") is not False]
        row = candidates[-1] if candidates else None
        recent_confirmed[level] = (
            {
                "direction": _segment_direction(row),
                "range": _segment_range(row),
                "idx": row.get("idx"),
                "t1": row.get("t1"),
                "t2": row.get("t2"),
            }
            if row
            else None
        )
    center_summary: dict[str, dict[str, Any] | None] = {}
    for level in ("L0", "L1"):
        centers = _centers(structure, level)
        center = centers[-1] if centers else None
        actual_start_time, actual_end_time = _center_time_range(structure, level, center) if center else (None, None)
        center_summary[level] = (
            {
                "level": level,
                "zd": _as_float(center.get("zd")),
                "zg": _as_float(center.get("zg")),
                "status": str(center.get("lifecycle_state") or ("CONFIRMED" if center.get("is_sure") is not False else "PENDING")),
                "is_sure": center.get("is_sure"),
                "start_time": center.get("start_time"),
                "end_time": center.get("end_time"),
                "actual_start_time": actual_start_time,
                "actual_end_time": actual_end_time,
            }
            if center
            else None
        )
    live_tail = any(
        str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN" or bool(center.get("is_live_tail"))
        for level in LEVELS
        for center in _centers(structure, level)
    )
    zones = _bsp_zones(structure)
    last_closed = str(rows[-1].get("closed_at") or rows[-1].get("time") or "") if rows else ""
    close = _as_float(rows[-1].get("close")) if rows else 0.0
    center_judgement = _center_judgement_details(close, center_summary, structure)
    close_judgement = str(center_judgement["judgement"])
    close_position = str(center_judgement["position"])
    uncertainty = bool(live_tail or sum(pending_levels.values()))
    trend_judgement = _trend_judgement(recent_confirmed, close_position, uncertain=uncertainty)
    confirmed_direction = any(
        str((recent_confirmed.get(level) or {}).get("direction") or "").strip().upper()
        in CONFIRMED_DIRECTION_VALUES
        for level in ("L1", "L2")
    )
    if close_position == "未知":
        observation = "尚未形成可用中枢边界，等待首次有效边界形成后再判断收盘相对位置；暂不外推结构延续。"
    elif not confirmed_direction:
        observation = "中枢已形成但L1/L2尚无确认方向，等待首次方向确认；暂不判断结构是否延伸。"
    else:
        position_text = "上方" if close_position == "上方" else "下方" if close_position == "下方" else "内部"
        observation = (
            f"若下一交易日新闭合K线仍在中枢{position_text}并延续最近确认方向，则观察结构是否延伸；"
            "若回到中枢边界内/外，先等待边界确认。"
        )
    if uncertainty:
        observation += " 当前存在pending或LIVE_TAIL_OPEN，以上判断不确定。"
    return {
        "symbol": str(spec.get("symbol") or ""),
        "name": str(spec.get("name") or INDEX_NAMES.get(str(spec.get("symbol") or ""), "")),
        "exchange": str(spec.get("exchange") or ""),
        "base_level": BASE_LEVEL,
        "last_closed": last_closed,
        "bar_count": len(rows),
        "close": close,
        "level_counts": level_counts,
        "pending_levels": pending_levels,
        "pending_total": sum(pending_levels.values()),
        "live_tail_open": live_tail,
        "recent_confirmed": recent_confirmed,
        "centers": center_summary,
        "bsp_zones": zones,
        "close_center_judgement": close_judgement,
        "close_center_position": close_position,
        "close_center_level": center_judgement.get("latest_level"),
        "close_center_end_time": center_judgement.get("latest_end_time"),
        "close_center_relative_positions": dict(center_judgement.get("relative_positions") or {}),
        "trend_judgement": trend_judgement,
        "uncertainty": uncertainty,
        "observation": observation,
    }


def _format_range(value: Any) -> str:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return "—"
    return f"{_as_float(value[0]):.3f}–{_as_float(value[1]):.3f}"


def _format_center(value: Any) -> str:
    if not isinstance(value, Mapping):
        return "无"
    return f"ZD={_as_float(value.get('zd')):.3f}, ZG={_as_float(value.get('zg')):.3f}（{value.get('status') or '未知'}）"


def _bsp_line(zones: Mapping[str, Sequence[Mapping[str, Any]]]) -> str:
    parts: list[str] = []
    for zone, label in (("confirmed", "confirmed"), ("watch", "watch"), ("history", "history")):
        codes = [str(row.get("bsp_code") or "") for row in zones.get(zone) or []]
        parts.append(f"{label}: {', '.join(codes) if codes else '无'}")
    return "；".join(parts)


def build_markdown_report(*, trade_date: str, results: Sequence[Mapping[str, Any]], gate: Mapping[str, Any] | None = None, last_closed: str = "") -> str:
    succeeded = sum(1 for row in results if row.get("ok") is True)
    lines = [
        f"# A股8个主要指数 1分钟结构日报（{trade_date}）",
        "",
        "## 口径",
        f"- 指数数量：{len(results)}（固定八指数，成功 {succeeded}/{len(INDEX_SPECS)}）",
        "- 数据入口：TDX `instrument=index`，级别：1M；只使用请求交易日以前的闭合K线。",
        f"- 交易日：{trade_date}；最后闭合：{last_closed or '未形成'}。",
        "- 结构链：Rust L0 → build_l0_to_l4_delivery → prepare_official_same_level_bundle → validate_l0_to_l4_sidepath_bundle → official BSP。",
        "",
        "## 市场结构总览",
    ]
    for row in results:
        summary = row.get("summary") if isinstance(row.get("summary"), Mapping) else row
        counts = summary.get("level_counts") or {}
        lines.append(
            f"- **{summary.get('name') or summary.get('symbol')}**（{summary.get('symbol')}）："
            f"L0/L1/L2/L3/L4 = {counts.get('L0', 0)}/{counts.get('L1', 0)}/{counts.get('L2', 0)}/{counts.get('L3', 0)}/{counts.get('L4', 0)}，"
            f"收盘 {summary.get('close', 0):.3f}，pending {summary.get('pending_total', 0)}，live tail {'是' if summary.get('live_tail_open') else '否'}。"
        )
    lines.extend(["", "## 指数逐节"])
    for row in results:
        summary = row.get("summary") if isinstance(row.get("summary"), Mapping) else row
        symbol = str(summary.get("symbol") or "")
        lines.extend(
            [
                f"### {summary.get('name') or symbol}（{symbol}）",
                f"- L0-L4数量：{summary.get('level_counts')}",
                f"- 最近确认 L1：方向 {((summary.get('recent_confirmed') or {}).get('L1') or {}).get('direction') or '无'}，区间 {_format_range(((summary.get('recent_confirmed') or {}).get('L1') or {}).get('range'))}。",
                f"- 最近确认 L2：方向 {((summary.get('recent_confirmed') or {}).get('L2') or {}).get('direction') or '无'}，区间 {_format_range(((summary.get('recent_confirmed') or {}).get('L2') or {}).get('range'))}。",
                f"- L0/L1中枢：{_format_center((summary.get('centers') or {}).get('L0'))}；{_format_center((summary.get('centers') or {}).get('L1'))}。",
                f"- boundary_pending：{summary.get('pending_total', 0)}（各级 {summary.get('pending_levels') or {}}）；LIVE_TAIL_OPEN：{'是' if summary.get('live_tail_open') else '否'}。",
                f"- official BSP 分区（1B/2B/3B/1S/2S/3S）：{_bsp_line(summary.get('bsp_zones') or {})}。",
                f"- 走势判定：{summary.get('trend_judgement') or '确认层级方向尚不足'}。",
                f"- 收盘相对中枢：最近中枢层级 {summary.get('close_center_level') or '未知'}；L0/L1相对位置 {summary.get('close_center_relative_positions') or {}}；{summary.get('close_center_judgement') or '未知'}。",
                f"- 下一交易日观察条件：{summary.get('observation') or '等待新闭合K线'}",
                f"- 不确定性：{'存在（pending/LIVE_TAIL_OPEN）' if summary.get('uncertainty') else '当前未见pending/LIVE_TAIL_OPEN，但结构仍只对已闭合K线成立'}。",
                "",
            ]
        )
    lines.extend(
        [
            "## 限制",
            "- 当前daily snapshot不发布未经causal outbox验证的实时2B/2S；历史形态不得表述为实时因果信号。",
            "- 本日报仅为结构审计与观察资料，非自动下单。",
        ]
    )
    if gate:
        lines.extend(["", f"<!-- gate: {json.dumps(dict(gate), ensure_ascii=False, sort_keys=True)} -->"])
    return "\n".join(lines) + "\n"


def build_html_report(*, trade_date: str, results: Sequence[Mapping[str, Any]], overview_name: str = "overview.png", last_closed: str = "", gate: Mapping[str, Any] | None = None) -> str:
    if not last_closed:
        values = [str(row.get("last_closed") or (row.get("summary") or {}).get("last_closed") or "") for row in results if isinstance(row, Mapping)]
        last_closed = min((value for value in values if value), default="")
    markdown = build_markdown_report(trade_date=trade_date, results=results, last_closed=last_closed, gate=gate)
    sections: list[str] = []
    for row in results:
        summary = row.get("summary") if isinstance(row.get("summary"), Mapping) else row
        direction = html.escape(str(summary.get("trend_judgement") or "确认方向尚不足"))
        center_level = html.escape(str(summary.get("close_center_level") or "未知"))
        center_position = html.escape(str(summary.get("close_center_position") or "未知"))
        center_judgement = html.escape(str(summary.get("close_center_judgement") or "未知"))
        observation = html.escape(str(summary.get("observation") or "等待新闭合K线"))
        sections.append(
            "<section><h2>"
            + html.escape(str(summary.get("name") or summary.get("symbol") or ""))
            + "（<span class='latin'>"
            + html.escape(str(summary.get("symbol") or ""))
            + "</span>）</h2><p>"
            + html.escape(f"L0-L4: {summary.get('level_counts')}; pending={summary.get('pending_total', 0)}; live_tail={summary.get('live_tail_open', False)}")
            + "</p><div class='decision'><p><strong>方向：</strong>"
            + direction
            + "</p><p><strong>最近中枢：</strong><span class='latin'>"
            + center_level
            + "</span>；<strong>相对位置：</strong>"
            + center_position
            + "；"
            + center_judgement
            + "</p><p><strong>下一交易日观察条件：</strong>"
            + observation
            + "</p></div><img loading='lazy' src='charts/"
            + html.escape(str(summary.get("symbol", "")).replace(".", "_"))
            + "_official.png' alt='"
            + html.escape(str(summary.get("name") or ""))
            + "结构图'></section>"
        )
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>A股8个主要指数1分钟结构日报 "
        + html.escape(trade_date)
        + "</title><style>body{font-family:KaiTi,'楷体',serif;margin:28px;color:#1f2937}"
        ".latin{font-family:'Times New Roman',serif}h1,h2{font-family:KaiTi,'楷体',serif}"
        "section{background:#fff;border:1px solid #d1d5db;padding:14px;margin:14px 0}"
        "img{max-width:100%;height:auto}.meta{background:#f3f4f6;padding:12px;white-space:pre-wrap}.decision{background:#fffbeb;border-left:4px solid #d97706;padding:8px 12px}.decision p{margin:4px 0}</style></head><body>"
        "<h1>A股8个主要指数 1分钟结构日报</h1><p class='meta'>"
        + html.escape(f"交易日：{trade_date}\n结构链：Rust L0 → official same-level → official BSP\n\n{markdown}")
        + "</p><img src='overview.png' alt='八指数结构总图'>"
        + "".join(sections)
        + "</body></html>"
    )


def _plot_font_setup(*, chinese_name: str = "KaiTi", latin_name: str = "Times New Roman") -> None:
    import matplotlib

    matplotlib.rcParams["font.family"] = [str(chinese_name), "楷体", "Microsoft YaHei", "DejaVu Sans"]
    matplotlib.rcParams["font.serif"] = [str(latin_name), "Times New Roman", "DejaVu Serif"]
    matplotlib.rcParams["axes.unicode_minus"] = False


def _font_properties(chinese_name: str = "KaiTi", latin_name: str = "Times New Roman") -> tuple[Any, Any]:
    from matplotlib.font_manager import FontProperties

    # Keep the requested families explicit on every artist.  Matplotlib may
    # still fall back when KaiTi/Times New Roman is not installed, but the
    # artifact remains auditable instead of relying on process-global state.
    return FontProperties(family=str(chinese_name)), FontProperties(family=str(latin_name))


def _apply_tick_fonts(axis: Any, latin_font: Any) -> None:
    for label in list(axis.get_xticklabels()) + list(axis.get_yticklabels()):
        label.set_fontproperties(latin_font)


def _legend_entries(axis: Any, *, max_entries: int) -> tuple[list[Any], list[str]]:
    """Deduplicate labels and reserve space for live/BSP semantic entries."""
    handles, labels = axis.get_legend_handles_labels()
    unique: dict[str, Any] = {}
    for handle, label in zip(handles, labels):
        text = str(label or "").strip()
        if text and text not in unique:
            unique[text] = handle
    required = ("LIVE_TAIL_OPEN", "BSP confirmed", "BSP watch", "BSP history")
    selected_labels = [label for label in required if label in unique]
    selected_labels.extend(label for label in unique if label not in selected_labels)
    # Required semantic entries are never dropped by truncation.  Other noisy
    # segment labels are the only entries eligible for the cap.
    selected_labels = selected_labels[: max(int(max_entries), len([label for label in required if label in unique]))]
    return [unique[label] for label in selected_labels], selected_labels


def _draw_mixed_title(
    axis: Any,
    *,
    name: str,
    chinese_font: Any,
    latin_font: Any,
    compact: bool = False,
) -> None:
    """Keep CJK and numeric/English title artists on their requested fonts."""
    axis.set_title(str(name or ""), loc="left", pad=18 if compact else 20, fontproperties=chinese_font)
    axis.text(
        0.46 if compact else 0.40,
        1.045,
        "1M",
        transform=axis.transAxes,
        ha="left",
        va="bottom",
        fontproperties=latin_font,
        fontsize=9 if compact else 11,
    )
    if not compact:
        axis.text(
            0.53,
            1.045,
            "official structure",
            transform=axis.transAxes,
            ha="left",
            va="bottom",
            fontproperties=latin_font,
            fontsize=9,
        )


def render_structure_chart(*, spec: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], structure: Mapping[str, Any], output_path: str | Path, image_size: Sequence[float] = (14.0, 7.0), dpi: int = 140, font_chinese: str = "KaiTi", font_latin: str = "Times New Roman") -> Path:
    """Render one chart from closed bars and official segment/center payloads."""
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    _plot_font_setup(chinese_name=font_chinese, latin_name=font_latin)
    chinese_font, latin_font = _font_properties(font_chinese, font_latin)
    path = Path(output_path)
    figure, axis = plt.subplots(figsize=(float(image_size[0]), float(image_size[1])))
    valid = [(_plot_datetime(row.get("time") or row.get("datetime")), _as_float(row.get("close"))) for row in rows if _plot_datetime(row.get("time") or row.get("datetime")) is not None]
    if valid:
        axis.plot([dt for dt, _ in valid], [value for _, value in valid], color="#374151", linewidth=0.8, label="1M close")
    level_seen: set[tuple[str, bool]] = set()
    for level in LEVELS:
        for segment in _level_rows(structure, level):
            t1 = _plot_datetime(segment.get("t1") or segment.get("start_time"))
            t2 = _plot_datetime(segment.get("t2") or segment.get("end_time")) or t1
            if t1 is None or t2 is None:
                continue
            p1 = _as_float(segment.get("p1") or segment.get("high") or segment.get("low"))
            p2 = _as_float(segment.get("p2") or segment.get("high") or segment.get("low"))
            pending = segment.get("is_sure") is False or str(segment.get("unit_type") or "").lower() == "boundary_pending"
            seen_key = (level, pending)
            axis.plot([t1, t2], [p1, p2], color="#9ca3af" if pending else LEVEL_COLORS[level], linestyle="--" if pending else "-", linewidth=1.2, alpha=0.92, label=(f"{level} pending" if pending else level) if seen_key not in level_seen else None)
            level_seen.add(seen_key)
            if pending:
                axis.axvspan(t1, t2, color="#9ca3af", alpha=0.06)
        for center in _centers(structure, level):
            raw_t1, raw_t2 = _center_time_range(structure, level, center)
            t1 = _plot_datetime(raw_t1)
            t2 = _plot_datetime(raw_t2) or t1
            zd, zg = _as_float(center.get("zd")), _as_float(center.get("zg"))
            if t1 is None or t2 is None or (zd == 0.0 and zg == 0.0):
                continue
            axis.fill_between([t1, t2], [zd, zd], [zg, zg], color=LEVEL_COLORS[level], alpha=0.08)
            if str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN" or center.get("is_live_tail"):
                axis.axvspan(t1, t2, edgecolor="#6b7280", facecolor="none", linestyle=":", linewidth=1.0, alpha=0.8, label="LIVE_TAIL_OPEN")
    zones = _bsp_zones(structure)
    zone_styles = (("confirmed", "#16a34a", "^"), ("watch", "#d97706", "o"), ("history", "#6b7280", "x"))
    for zone, color, marker in zone_styles:
        for event in zones.get(zone) or []:
            dt = _plot_datetime(event.get("event_time") or event.get("time"))
            price = _as_float(event.get("event_price") or event.get("price"))
            if dt is not None and price:
                axis.scatter([dt], [price], c=color, marker=marker, s=32, zorder=5, label=f"BSP {zone}")
    # Always expose the three BSP semantics in the legend, even when a daily
    # snapshot has no event in one of the buckets.
    for zone, color, marker in zone_styles:
        if f"BSP {zone}" not in axis.get_legend_handles_labels()[1]:
            axis.add_line(Line2D([], [], color=color, marker=marker, linestyle="None", label=f"BSP {zone}"))
    _draw_mixed_title(axis, name=str(spec.get("name", "")), chinese_font=chinese_font, latin_font=latin_font)
    axis.text(0.99, 1.045, str(spec.get("symbol", "")), transform=axis.transAxes, ha="right", va="bottom", fontproperties=latin_font, fontsize=9)
    axis.set_xlabel("时间", fontproperties=chinese_font)
    axis.set_ylabel("价格", fontproperties=chinese_font)
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M", tz=SHANGHAI))
    axis.grid(True, alpha=0.2)
    _apply_tick_fonts(axis, latin_font)
    handles, labels = _legend_entries(axis, max_entries=12)
    if handles:
        axis.legend(handles, labels, loc="best", fontsize=8, prop=latin_font)
    figure.autofmt_xdate()
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp.png")
    figure.savefig(temporary, dpi=int(dpi), format="png")
    plt.close(figure)
    os.replace(temporary, path)
    return path


def render_overview_chart(*, results: Sequence[Mapping[str, Any]], output_path: str | Path, image_size: Sequence[float] = (20.0, 10.0), dpi: int = 140, font_chinese: str = "KaiTi", font_latin: str = "Times New Roman") -> Path:
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    _plot_font_setup(chinese_name=font_chinese, latin_name=font_latin)
    chinese_font, latin_font = _font_properties(font_chinese, font_latin)
    path = Path(output_path)
    figure, axes = plt.subplots(2, 4, figsize=(float(image_size[0]), float(image_size[1])), squeeze=False)
    zone_styles = (("confirmed", "#16a34a", "^"), ("watch", "#d97706", "o"), ("history", "#6b7280", "x"))
    for axis, row in zip(axes.ravel(), results):
        spec = row.get("spec") if isinstance(row.get("spec"), Mapping) else row
        rows = row.get("klines") or []
        valid = [(_plot_datetime(item.get("time")), _as_float(item.get("close"))) for item in rows if isinstance(item, Mapping) and _plot_datetime(item.get("time")) is not None]
        if valid:
            axis.plot([dt for dt, _ in valid], [value for _, value in valid], color="#374151", linewidth=0.7, label="1M close")
            axis.xaxis.set_major_locator(mdates.AutoDateLocator(tz=SHANGHAI, minticks=3, maxticks=6))
            axis.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M", tz=SHANGHAI))
        structure = row.get("structure") if isinstance(row.get("structure"), Mapping) else {}
        level_seen: set[tuple[str, bool]] = set()
        for level in LEVELS:
            for segment in _level_rows(structure, level):
                t1 = _plot_datetime(segment.get("t1") or segment.get("start_time"))
                t2 = _plot_datetime(segment.get("t2") or segment.get("end_time")) or t1
                if t1 is None or t2 is None:
                    continue
                p1 = _as_float(segment.get("p1") or segment.get("high") or segment.get("low"))
                p2 = _as_float(segment.get("p2") or segment.get("high") or segment.get("low"))
                pending = segment.get("is_sure") is False or str(segment.get("unit_type") or "").lower() == "boundary_pending"
                seen_key = (level, pending)
                axis.plot([t1, t2], [p1, p2], color="#9ca3af" if pending else LEVEL_COLORS[level], linewidth=0.75 if level == "L0" else 1.0, linestyle="--" if pending else "-", alpha=0.85, label=(f"{level} pending" if pending else level) if seen_key not in level_seen else None)
                level_seen.add(seen_key)
                if pending:
                    axis.axvspan(t1, t2, color="#9ca3af", alpha=0.05)
            for center in _centers(structure, level):
                raw_t1, raw_t2 = _center_time_range(structure, level, center)
                t1 = _plot_datetime(raw_t1)
                t2 = _plot_datetime(raw_t2) or t1
                zd, zg = _as_float(center.get("zd")), _as_float(center.get("zg"))
                if t1 is not None and t2 is not None and not (zd == 0.0 and zg == 0.0):
                    axis.fill_between([t1, t2], [zd, zd], [zg, zg], color=LEVEL_COLORS[level], alpha=0.08)
                    if str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN" or center.get("is_live_tail"):
                        axis.axvspan(t1, t2, edgecolor="#6b7280", facecolor="none", linestyle=":", linewidth=0.8, alpha=0.8, label="LIVE_TAIL_OPEN")
        zones = _bsp_zones(structure)
        for zone, color, marker in zone_styles:
            for event in zones.get(zone) or []:
                dt = _plot_datetime(event.get("event_time") or event.get("time"))
                price = _as_float(event.get("event_price") or event.get("price"))
                if dt is not None and price:
                    axis.scatter([dt], [price], c=color, marker=marker, s=18, zorder=5, label=f"BSP {zone}")
            if f"BSP {zone}" not in axis.get_legend_handles_labels()[1]:
                axis.add_line(Line2D([], [], color=color, marker=marker, linestyle="None", label=f"BSP {zone}"))
        summary = row.get("summary") if isinstance(row.get("summary"), Mapping) else {}
        _draw_mixed_title(axis, name=str(spec.get("name", "")), chinese_font=chinese_font, latin_font=latin_font, compact=True)
        # Keep the Latin symbol in the upper-right title band and place the
        # count box below it so neither annotation collides with the title.
        axis.text(0.98, 1.045, str(spec.get("symbol", "")), transform=axis.transAxes, ha="right", va="bottom", fontsize=8, fontproperties=latin_font)
        axis.text(0.98, 0.91, f"L0-L4 {summary.get('level_counts', {})}", transform=axis.transAxes, ha="right", va="top", fontsize=7, fontproperties=latin_font, bbox={"facecolor": "white", "alpha": 0.7, "edgecolor": "none", "pad": 2})
        axis.grid(True, alpha=0.18)
        _apply_tick_fonts(axis, latin_font)
        handles, labels = _legend_entries(axis, max_entries=10)
        if handles:
            # Keep the count box at upper-right and reserve lower-left for the
            # semantic legend so the two annotations cannot overlap.
            axis.legend(handles, labels, loc="lower left", fontsize=6, prop=latin_font)
    for axis in axes.ravel()[len(results):]:
        axis.axis("off")
    # Split the mixed figure title so digits/English use Times New Roman.
    figure.text(0.03, 0.985, "A股8个主要指数", fontproperties=chinese_font, fontsize=16, ha="left", va="top")
    figure.text(0.42, 0.985, "1M", fontproperties=latin_font, fontsize=16, ha="left", va="top")
    figure.text(0.49, 0.985, "official structure overview", fontproperties=latin_font, fontsize=12, ha="left", va="top")
    figure.tight_layout(rect=(0, 0, 1, 0.95))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp.png")
    figure.savefig(temporary, dpi=int(dpi), format="png")
    plt.close(figure)
    os.replace(temporary, path)
    return path


def _resolve_path(value: Any, *, base: Path, default: Path) -> Path:
    path = Path(str(value)) if value not in (None, "") else default
    return path if path.is_absolute() else (base / path)


def load_major_indices_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    payload = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, Mapping):
        raise MajorIndexError("major indices config must be an object")
    config = dict(payload)
    base = config_path.parent
    config["config_path"] = str(config_path.resolve())
    # ``calendar_path`` is accepted as a descriptive alias for callers that
    # use the planner's terminology; the normalized config keeps the runtime
    # key stable.
    calendar_value = config.get("trading_calendar") or config.get("calendar_path")
    config["trading_calendar"] = str(_resolve_path(calendar_value, base=base, default=base / "a_share_trading_calendar_2026.json").resolve())
    for key, fallback in (("cache_root", base / "../../../var/a_share/major_indices/cache"), ("runtime_root", base / "../../../var/a_share/major_indices/runtime"), ("output_root", base / "../../../var/a_share/major_indices/output"), ("state_root", base / "../../../var/a_share/major_indices/state")):
        config[key] = str(_resolve_path(config.get(key), base=base, default=fallback).resolve())
    rust_bin = _resolve_path(config.get("rust_bin"), base=base.parent, default=base.parent / "target" / "release" / "seg_runner.exe")
    config["rust_bin"] = str(rust_bin.resolve())
    config["indices"] = [dict(item) for item in validate_index_universe(config.get("indices"))]
    return config


def _validate_runtime_config(config: Mapping[str, Any]) -> None:
    if str(config.get("data_source") or "").lower() != "tdx":
        raise MajorIndexError("production_data_source_must_be_tdx")
    if str(config.get("instrument") or "").lower() != "index":
        raise MajorIndexError("production_instrument_must_be_index")
    if str(config.get("base_level") or "").upper() != BASE_LEVEL:
        raise MajorIndexError("production_base_level_must_be_1M")
    validate_index_universe(config.get("indices"))


def _read_json_if_present(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return dict(payload) if isinstance(payload, Mapping) else None


def _timestamp_microseconds(value: Any) -> int:
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    utc_value = parsed.astimezone(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = utc_value - epoch
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _run_order(payload: Mapping[str, Any]) -> tuple[int, str, str]:
    # Published/finished timestamps are authoritative.  The run-id nonce is
    # only a deterministic tie-break when timestamps are exactly equal.
    timestamp = payload.get("published_at") or payload.get("finished_at")
    match = RUN_ID_PATTERN.match(str(payload.get("run_id") or ""))
    nonce = match.group("nonce") if match else str(payload.get("run_id") or "")
    return _timestamp_microseconds(timestamp), nonce, str(payload.get("run_id") or "")


def _pointer_sort_key(payload: Mapping[str, Any]) -> tuple[str, tuple[int, str, str]]:
    return str(payload.get("trade_date") or ""), _run_order(payload)


def _compact_analysis_result(item: Mapping[str, Any], *, structure_artifact: Mapping[str, Any] | None = None) -> dict[str, Any]:
    analysis = item.get("analysis") if isinstance(item.get("analysis"), Mapping) else {}
    structure = item.get("structure") if isinstance(item.get("structure"), Mapping) else {}
    event_bundle = structure.get("bsp") or structure.get("bsp_events") or {}
    contract = structure.get("contract_validation") or analysis.get("contract_validation") or {}
    diagnostics = structure.get("prospective_tail_diagnostics") or analysis.get("prospective_tail_diagnostics") or {}
    return {
        "official_engine": str(analysis.get("official_engine") or structure.get("official_engine") or ""),
        "schema_version": str(structure.get("schema_version") or ""),
        "symbol": str(structure.get("symbol") or item.get("symbol") or ""),
        "base_level": str(structure.get("base_level") or BASE_LEVEL),
        "level_counts": dict(analysis.get("level_counts") or {}),
        "contract_validation": {"passed": contract.get("passed") is True, "errors": list(contract.get("errors") or [])[:5]},
        "bsp": {"status": str(event_bundle.get("status") or ""), "event_count": len(event_bundle.get("events") or []), "prospective_count": len(event_bundle.get("prospective_tail_setups") or [])},
        "signal_status": str(analysis.get("signal_status") or structure.get("signal_status") or ""),
        "prospective_tail_diagnostics": {"status": str(diagnostics.get("status") or ""), "reason": str(diagnostics.get("reason") or "")},
        "structure_artifact": dict(structure_artifact or {}),
    }


def _compact_summary(summary: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(summary, Mapping):
        return None
    zones = summary.get("bsp_zones") if isinstance(summary.get("bsp_zones"), Mapping) else {}
    return {
        "symbol": summary.get("symbol"),
        "name": summary.get("name"),
        "base_level": summary.get("base_level"),
        "last_closed": summary.get("last_closed"),
        "bar_count": summary.get("bar_count"),
        "close": summary.get("close"),
        "level_counts": dict(summary.get("level_counts") or {}),
        "pending_levels": dict(summary.get("pending_levels") or {}),
        "pending_total": summary.get("pending_total"),
        "live_tail_open": bool(summary.get("live_tail_open")),
        "recent_confirmed": dict(summary.get("recent_confirmed") or {}),
        "centers": dict(summary.get("centers") or {}),
        "bsp_zones": {zone: [{"bsp_code": row.get("bsp_code"), "event_time": row.get("event_time") or row.get("time")} for row in zones.get(zone) or [] if isinstance(row, Mapping)] for zone in ("confirmed", "watch", "history")},
        "trend_judgement": summary.get("trend_judgement"),
        "close_center_judgement": summary.get("close_center_judgement"),
        "close_center_position": summary.get("close_center_position"),
        "close_center_level": summary.get("close_center_level"),
        "close_center_end_time": summary.get("close_center_end_time"),
        "close_center_relative_positions": dict(summary.get("close_center_relative_positions") or {}),
        "uncertainty": bool(summary.get("uncertainty")),
        "observation": summary.get("observation"),
    }


def _run_id(trade_date: str) -> str:
    return f"major_indices_{trade_date}_{now_shanghai().strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:10]}"


def _manifest_base(*, trade_date: str, run_id: str, status: str, calendar_status: str, runtime_dir: Path, reason: str = "") -> dict[str, Any]:
    return {
        "schema_version": "a_share_major_indices_daily_manifest_v1",
        "trade_date": trade_date,
        "run_id": run_id,
        "status": status,
        "ok": status == "SUCCEEDED",
        "calendar_status": calendar_status,
        "runtime_dir": str(runtime_dir.resolve()),
        "official_engine": "sidepath_same_level",
        "base_level": BASE_LEVEL,
        "instrument": "index",
        "reason": reason,
        "started_at": now_shanghai().isoformat(timespec="seconds"),
        "telegram": {"sent": False, "reason": "not_configured"},
    }


def run_major_indices_daily(
    *,
    config: Mapping[str, Any],
    trade_date: str | None = None,
    no_refresh: bool = False,
    run_id: str | None = None,
    fetcher: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    analyzer: Callable[..., Mapping[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute one isolated 8/8 run and atomically promote success only."""
    if config.get("analysis_enabled") is False:
        raise RuntimeError("A股指数分析已停用")
    cfg = dict(config)
    _validate_runtime_config(cfg)
    indices = validate_index_universe(cfg.get("indices"))
    calendar_path = cfg.get("trading_calendar") or cfg.get("calendar_path")
    calendar = TradingCalendar(calendar_path if calendar_path else TradingCalendar.from_default().path)
    close_time = _calendar_session_close(cfg)
    current = now or now_shanghai()
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    else:
        current = current.astimezone(SHANGHAI)
    try:
        target, resolution = resolve_major_index_trade_date(calendar, trade_date, now=current, session_close=close_time)
    except MajorIndexError as exc:
        # Persist every date-resolution rejection as a terminal manifest.  An
        # automatic UNKNOWN calendar gap has no valid trading date, so the
        # current Shanghai calendar date is used only as the quarantine
        # directory; no data fetch or success promotion is attempted.
        if trade_date in (None, ""):
            target = current.date().isoformat()
            resolution = "automatic_rejected"
        else:
            target = _date(trade_date).isoformat()
            resolution = "explicit_rejected"
        calendar_status = calendar.status(target)
        rid = str(run_id or _run_id(target))
        runtime_dir = Path(str(cfg["runtime_root"])) / target / rid
        if runtime_dir.exists():
            raise MajorIndexError(f"run_id_reuse_rejected: {runtime_dir}")
        runtime_dir.mkdir(parents=True, exist_ok=False)
        manifest = _manifest_base(trade_date=target, run_id=rid, status="FAILED_PREFLIGHT", calendar_status=calendar_status, runtime_dir=runtime_dir)
        manifest.update({"requested_trade_date": str(trade_date), "trade_date_resolution": resolution, "reason": str(exc), "finished_at": now_shanghai().isoformat(timespec="seconds")})
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        return manifest
    calendar_status = calendar.status(target)
    rid = str(run_id or _run_id(target))
    runtime_root = Path(str(cfg["runtime_root"]))
    runtime_dir = runtime_root / target / rid
    if runtime_dir.exists():
        raise MajorIndexError(f"run_id_reuse_rejected: {runtime_dir}")
    runtime_dir.mkdir(parents=True, exist_ok=False)
    manifest = _manifest_base(trade_date=target, run_id=rid, status="STARTED", calendar_status=calendar_status, runtime_dir=runtime_dir)
    manifest.update({
        "requested_trade_date": None if trade_date in (None, "") else str(trade_date),
        "trade_date_resolution": resolution,
        "session_close": close_time.isoformat(),
        "lookback_days": max(1, int(cfg.get("lookback_days", 183))),
    })
    _atomic_write_json(runtime_dir / "manifest.json", manifest)
    if calendar_status == "CLOSED":
        manifest.update({"status": "SKIPPED", "ok": False, "reason": "calendar_closed", "finished_at": now_shanghai().isoformat(timespec="seconds")})
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        return manifest
    if calendar_status != "OPEN":
        manifest.update({"status": "FAILED_PREFLIGHT", "ok": False, "reason": "calendar_unknown_fail_closed", "finished_at": now_shanghai().isoformat(timespec="seconds")})
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        return manifest

    target_date = _date(target)
    start_dt = datetime.combine(target_date - timedelta(days=max(1, int(cfg.get("lookback_days", 183)))), time(0, 0))
    end_dt_exclusive = datetime.combine(target_date + timedelta(days=1), time(0, 0))
    results: list[dict[str, Any]] = []
    analyze = analyzer or analyze_official_snapshot
    for spec in indices:
        symbol = spec["symbol"]
        result: dict[str, Any] = {"spec": dict(spec), "symbol": symbol, "name": spec["name"], "ok": False}
        try:
            normalization_audit: list[dict[str, Any]] = []
            rows = load_or_fetch_index_klines(
                symbol=symbol,
                cache_root=cfg["cache_root"],
                start_dt=start_dt,
                end_dt_exclusive=end_dt_exclusive,
                refresh=not no_refresh and bool(cfg.get("refresh", True)),
                data_source="tdx",
                max_retry=max(1, int(cfg.get("max_retry", 3))),
                max_bars=max(800, int(cfg.get("max_bars", 120_000))),
                bar_time_semantics=str(cfg.get("bar_time_semantics") or "end"),
                fetcher=fetcher,
                normalization_audit=normalization_audit,
            )
            closed_rows, last_closed = select_closed_index_klines(
                rows,
                trade_date=target,
                session_close=close_time.isoformat(),
                bar_time_semantics=str(cfg.get("bar_time_semantics") or "end"),
                symbol=symbol,
            )
            minimum = max(1, int(cfg.get("min_kline_count", 800)))
            if len(closed_rows) < minimum:
                raise IndexDataError(f"kline_count_below_{minimum}: {len(closed_rows)}")
            analysis = dict(
                analyze(
                    symbol=symbol,
                    base_level=BASE_LEVEL,
                    klines=closed_rows,
                    rust_bin=cfg["rust_bin"],
                    rust_timeout_seconds=max(1, int(cfg.get("rust_timeout_seconds", 300))),
                    bsp_expire_minutes=max(1, int(cfg.get("bsp_expire_minutes", 1_440))),
                    require_prospective=bool(cfg.get("require_prospective", False)),
                    include_structure_bundle=True,
                )
            )
            structure = _validate_official_analysis(symbol=symbol, analysis=analysis)
            summary = summarize_structure(spec=spec, rows=closed_rows, analysis={**analysis, "structure_bundle": structure})
            result.update({"ok": True, "last_closed": last_closed, "klines": closed_rows, "analysis": analysis, "structure": structure, "summary": summary, "normalization_audit": normalization_audit})
        except Exception as exc:
            result.update({"ok": False, "reason": str(exc), "failure_type": type(exc).__name__})
        results.append(result)

    success_count = sum(1 for item in results if item.get("ok") is True)
    gate = {"required": len(indices), "success_count": success_count, "passed": success_count == len(indices), "failed_symbols": [item["symbol"] for item in results if item.get("ok") is not True]}

    def compact_payload(structure_artifacts: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        artifacts = structure_artifacts or {}
        return {
            "schema_version": "a_share_major_indices_daily_analysis_v1",
            "analysis_format": "compact_summary_with_artifact_hashes_v2",
            "trade_date": target,
            "run_id": rid,
            "base_level": BASE_LEVEL,
            "instrument": "index",
            "gate": gate,
            "results": [
                {
                    "spec": dict(item.get("spec") or {}),
                    "symbol": item.get("symbol"),
                    "name": item.get("name"),
                    "ok": bool(item.get("ok")),
                    "reason": item.get("reason"),
                    "failure_type": item.get("failure_type"),
                    "last_closed": item.get("last_closed"),
                    "kline_count": len(item.get("klines") or []) if item.get("ok") else 0,
                    "normalization_audit": list(item.get("normalization_audit") or []) if item.get("ok") else [],
                    "summary": _compact_summary(item.get("summary")) if item.get("ok") else None,
                    "analysis": _compact_analysis_result(item, structure_artifact=artifacts.get(str(item.get("symbol")))) if item.get("ok") else None,
                }
                for item in results
            ],
        }

    try:
        _atomic_write_json(runtime_dir / "analysis.json", compact_payload())
    except Exception as exc:
        manifest.update({"status": "FAILED_ARTIFACTS", "ok": False, "reason": f"analysis_artifact_write_failed: {exc}", "finished_at": now_shanghai().isoformat(timespec="seconds")})
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        return manifest
    if not gate["passed"]:
        manifest.update({"status": "FAILED", "ok": False, "gate": gate, "finished_at": now_shanghai().isoformat(timespec="seconds")})
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        return manifest

    charts_dir = runtime_dir / "charts"
    structures_dir = runtime_dir / "structures"
    output_dir = Path(str(cfg["output_root"])) / target / rid
    try:
        if output_dir.exists():
            raise MajorIndexError(f"output_run_id_reuse_rejected: {output_dir}")
        structure_artifacts: dict[str, dict[str, Any]] = {}
        for item in results:
            symbol = str(item["symbol"])
            structure_path = structures_dir / f"{symbol.replace('.', '_')}_official_bundle.json"
            _atomic_write_json(structure_path, item["structure"])
            structure_artifacts[symbol] = validate_artifacts({"structure": structure_path}, min_bytes=1)["structure"]
        _atomic_write_json(runtime_dir / "analysis.json", compact_payload(structure_artifacts))
        for item in results:
            symbol = str(item["symbol"])
            image_cfg = cfg.get("image", {}) if isinstance(cfg.get("image"), Mapping) else {}
            render_structure_chart(spec=item["spec"], rows=item["klines"], structure=item["structure"], output_path=charts_dir / f"{symbol.replace('.', '_')}_official.png", image_size=image_cfg.get("chart_size", (14, 7)), dpi=int(image_cfg.get("dpi", 140)), font_chinese=str(image_cfg.get("font_chinese", "KaiTi")), font_latin=str(image_cfg.get("font_latin", "Times New Roman")))
        image_cfg = cfg.get("image", {}) if isinstance(cfg.get("image"), Mapping) else {}
        overview_path = render_overview_chart(results=results, output_path=runtime_dir / "overview.png", image_size=image_cfg.get("overview_size", (20, 10)), dpi=int(image_cfg.get("dpi", 140)), font_chinese=str(image_cfg.get("font_chinese", "KaiTi")), font_latin=str(image_cfg.get("font_latin", "Times New Roman")))
        last_closed_values = [str(item.get("last_closed") or "") for item in results]
        last_closed = min(last_closed_values) if last_closed_values else ""
        report_md = build_markdown_report(trade_date=target, results=results, gate=gate, last_closed=last_closed)
        _atomic_write_text(runtime_dir / "report.md", report_md)
        _atomic_write_text(runtime_dir / "report.html", build_html_report(trade_date=target, results=results, last_closed=last_closed, gate=gate))
        # The run-id directory is unique and written with atomic per-file
        # replacements; publication is only promoted after every artifact is
        # validated and copied to the independent output root.
        runtime_artifacts: dict[str, str | Path] = {
            "analysis": runtime_dir / "analysis.json",
            "report_md": runtime_dir / "report.md",
            "report_html": runtime_dir / "report.html",
            "overview": overview_path,
        }
        runtime_artifacts.update({f"chart_{path.stem}": path for path in charts_dir.glob("*.png")})
        runtime_artifacts.update({f"structure_{path.stem}": path for path in structures_dir.glob("*.json")})
        validated_runtime = validate_artifacts(runtime_artifacts, min_bytes=1)
        for relative in (Path("report.md"), Path("report.html"), Path("overview.png"), Path("analysis.json")):
            _atomic_write_bytes(output_dir / relative, (runtime_dir / relative).read_bytes())
        for source_root, relative_root in ((charts_dir, Path("charts")), (structures_dir, Path("structures"))):
            for source in source_root.glob("*"):
                if source.is_file():
                    _atomic_write_bytes(output_dir / relative_root / source.name, source.read_bytes())
        output_artifacts: dict[str, str | Path] = {key: output_dir / Path(str(path).replace(str(runtime_dir), "").lstrip("\\/")) for key, path in runtime_artifacts.items()}
        validated_output = validate_artifacts(output_artifacts, min_bytes=1)
        finished_at = now_shanghai().isoformat()
        manifest.update({"status": "SUCCEEDED", "ok": True, "gate": gate, "finished_at": finished_at, "output_dir": str(output_dir.resolve()), "artifacts": {"runtime": validated_runtime, "output": validated_output}})
        state_root = Path(str(cfg["state_root"]))
        latest_payload = {"schema_version": "a_share_major_indices_latest_success_v1", "trade_date": target, "run_id": rid, "runtime_dir": str(runtime_dir.resolve()), "manifest_path": str((runtime_dir / "manifest.json").resolve()), "published_at": finished_at}
        latest_root = state_root.parent / "latest_success.json"
        existing = _read_json_if_present(latest_root) or _read_json_if_present(state_root / "latest_success.json")
        pointer_updated = existing is None or _pointer_sort_key(latest_payload) > _pointer_sort_key(existing)
        manifest["latest_pointer"] = {"path": str(latest_root.resolve()), "updated": pointer_updated, "previous": existing}
        # Persist the successful manifest before promotion.  The canonical
        # pointer is written last, so any failure before that write leaves the
        # previous success pointer untouched.
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        canonical_published = False
        if pointer_updated:
            # Canonical root is authoritative and is published first.  A
            # mirror failure must not downgrade an already successful run.
            _atomic_write_json(latest_root, latest_payload)
            canonical_published = True
            manifest["latest_pointer"]["canonical_published"] = True
            mirror_path = state_root / "latest_success.json"
            if mirror_path.resolve() != latest_root.resolve():
                try:
                    _atomic_write_json(mirror_path, latest_payload)
                except Exception as mirror_exc:
                    manifest["latest_pointer"]["mirror_warning"] = f"{type(mirror_exc).__name__}: {mirror_exc}"
                    try:
                        _atomic_write_json(runtime_dir / "manifest.json", manifest)
                    except Exception:
                        pass
            try:
                _atomic_write_json(runtime_dir / "manifest.json", manifest)
            except Exception:
                # The canonical pointer and the earlier SUCCEEDED manifest are
                # already durable; a warning field is non-authoritative.
                pass
        return manifest
    except Exception as exc:
        if "canonical_published" in locals() and canonical_published:
            manifest["latest_pointer"]["canonical_published"] = True
            manifest["latest_pointer"].setdefault("mirror_warning", "")
            try:
                _atomic_write_json(runtime_dir / "manifest.json", manifest)
            except Exception:
                pass
            return manifest
        manifest.update({"status": "FAILED_ARTIFACTS", "ok": False, "gate": gate, "reason": f"artifact_publish_failed: {type(exc).__name__}: {exc}", "finished_at": now_shanghai().isoformat(timespec="seconds")})
        _atomic_write_json(runtime_dir / "manifest.json", manifest)
        return manifest

def run_major_indices_daily_locked(**kwargs: Any) -> dict[str, Any]:
    config = dict(kwargs["config"])
    if config.get("analysis_enabled") is False:
        raise RuntimeError("A股指数分析已停用")
    lock_path = Path(str(config["state_root"])) / "major_indices_daily.lock"
    with RunLock(lock_path):
        return run_major_indices_daily(**kwargs)


# Descriptive aliases kept for callers that use the planner terminology.  The
# implementation remains one lane; these do not introduce a second algorithm.
MAJOR_INDEX_SPECS = INDEX_SPECS


def fetch_index_closed_klines(
    *,
    symbol: str,
    trade_date: str,
    cache_root: str | Path,
    lookback_days: int = 183,
    refresh: bool = True,
    **kwargs: Any,
) -> tuple[list[dict[str, Any]], str]:
    target = _date(trade_date)
    options = dict(kwargs)
    session_close = str(options.pop("session_close", "15:00:00"))
    bar_time_semantics = str(options.pop("bar_time_semantics", "end"))
    rows = load_or_fetch_index_klines(
        symbol=symbol,
        cache_root=cache_root,
        start_dt=datetime.combine(target - timedelta(days=max(1, int(lookback_days))), time(0, 0)),
        end_dt_exclusive=datetime.combine(target + timedelta(days=1), time(0, 0)),
        refresh=refresh,
        bar_time_semantics=bar_time_semantics,
        **options,
    )
    return select_closed_index_klines(rows, trade_date=target.isoformat(), session_close=session_close, bar_time_semantics=bar_time_semantics, symbol=symbol)


def analyze_major_index(*, spec: Mapping[str, Any], klines: Sequence[Mapping[str, Any]], config: Mapping[str, Any], analyzer: Callable[..., Mapping[str, Any]] | None = None) -> dict[str, Any]:
    fn = analyzer or analyze_official_snapshot
    return dict(
        fn(
            symbol=str(spec["symbol"]),
            base_level=BASE_LEVEL,
            klines=klines,
            rust_bin=str(config["rust_bin"]),
            rust_timeout_seconds=max(1, int(config.get("rust_timeout_seconds", 300))),
            bsp_expire_minutes=max(1, int(config.get("bsp_expire_minutes", 1_440))),
            require_prospective=bool(config.get("require_prospective", False)),
            include_structure_bundle=True,
        )
    )


def summarize_major_index_structure(*, spec: Mapping[str, Any], klines: Sequence[Mapping[str, Any]], analysis: Mapping[str, Any]) -> dict[str, Any]:
    return summarize_structure(spec=spec, rows=klines, analysis=analysis)


def render_major_index_markdown(*, trade_date: str, summary: Mapping[str, Any]) -> str:
    return build_markdown_report(trade_date=trade_date, results=[{"summary": dict(summary)}])


def render_major_index_chart_png(*, spec: Mapping[str, Any], klines: Sequence[Mapping[str, Any]], structure: Mapping[str, Any], output_path: str | Path, **kwargs: Any) -> Path:
    return render_structure_chart(spec=spec, rows=klines, structure=structure, output_path=output_path, **kwargs)


def render_major_indices_overview_png(*, results: Sequence[Mapping[str, Any]], output_path: str | Path, **kwargs: Any) -> Path:
    return render_overview_chart(results=results, output_path=output_path, **kwargs)


write_major_indices_run = run_major_indices_daily_locked


__all__ = [
    "BASE_LEVEL",
    "BSP_CODES",
    "INDEX_NAMES",
    "INDEX_SPECS",
    "MAJOR_INDEX_SPECS",
    "INDEX_SYMBOLS",
    "IndexDataError",
    "MajorIndexError",
    "build_html_report",
    "build_markdown_report",
    "fetch_index_klines",
    "fetch_index_closed_klines",
    "analyze_major_index",
    "index_cache_path",
    "load_major_indices_config",
    "load_or_fetch_index_klines",
    "render_overview_chart",
    "render_structure_chart",
    "render_major_index_markdown",
    "render_major_index_chart_png",
    "render_major_indices_overview_png",
    "resolve_major_index_trade_date",
    "run_major_indices_daily",
    "run_major_indices_daily_locked",
    "select_closed_index_klines",
    "summarize_structure",
    "summarize_major_index_structure",
    "validate_index_universe",
    "write_major_indices_run",
]
