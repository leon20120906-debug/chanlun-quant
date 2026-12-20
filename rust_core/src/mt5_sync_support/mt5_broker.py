"""Single-session MT5 broker process and validated stage-file client.

The periodic runner owns one :class:`Mt5BrokerSupervisor` for a cycle.  The
supervisor process is the only process that imports/initialises MetaTrader5;
analysis workers receive a small, pickleable client endpoint and read large
responses from cycle/stub/request-isolated stage files.
"""
from __future__ import annotations

import hashlib
import json
import math
import multiprocessing as mp
import numbers
import os
import re
import shutil
import subprocess
import time
import traceback
import uuid
import calendar
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

BROKER_SCHEMA_VERSION = "mt5_broker_stage_v1"
BROKER_RESPONSE_SCHEMA_VERSION = "mt5_broker_response_v1"
DEFAULT_BROKER_START_TIMEOUT = 75.0
DEFAULT_BROKER_REQUEST_TIMEOUT = 120.0
TERMINAL_CALL_FAILED_TEXT = "terminal call failed"
DEFAULT_BROKER_CLEANUP_TIMEOUT = 3.0
MAX_MT5_INITIALIZE_TIMEOUT_MS = 60_000
BROKER_IDENTITY_RESERVE_SECONDS = 1.0
RUNTIME_RECONNECT_TIMEOUT_SECONDS = 12.0
RUNTIME_RECONNECT_RETRY_DELAYS = (1.0, 2.0)


class Mt5BrokerError(RuntimeError):
    """Base class for broker/session errors."""


class Mt5BrokerTimeout(Mt5BrokerError):
    """The broker request exceeded its single absolute deadline."""


class Mt5BrokerStageError(Mt5BrokerError):
    """A stage response was missing, tampered with, or bound incorrectly."""


class Mt5BrokerTerminalCallFailed(Mt5BrokerError):
    """MT5 reported a terminal-call failure; the session must be replaced."""


class Mt5BrokerStaleGeneration(Mt5BrokerError):
    """A response belongs to an older broker generation."""


class Mt5BrokerConnectionUnavailable(Mt5BrokerError):
    """The bound terminal is running but its authenticated link is unavailable."""


def _safe_component(value: object) -> str:
    raw = str(value or "").strip()
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
    return f"{text[:140] or 'unknown'}_{digest}"


def _append_bootstrap_log(path: str | Path | None, payload: Mapping[str, Any]) -> None:
    """Best-effort generation-scoped startup evidence; never changes broker state."""
    if not path:
        return
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "schema_version": "mt5_broker_bootstrap_v1",
            "recorded_at": datetime.now().isoformat(),
            **dict(payload),
        }
        with target.open("a", encoding="utf-8", buffering=1) as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    except Exception:
        # Bootstrap diagnostics are intentionally non-authoritative.  A log
        # filesystem failure must not become an MT5 connection failure.
        pass


def _parse_time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
    ):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _dt_text(value: datetime) -> str:
    return value.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def _local_epoch(value: datetime) -> int:
    """Match legacy ``datetime.timestamp()`` for a naive local boundary."""
    try:
        return int(value.replace(tzinfo=None).timestamp())
    except (OverflowError, OSError, ValueError):
        return int(calendar.timegm(value.replace(tzinfo=None).timetuple()))


def _utc_epoch_text(value: object) -> int | None:
    parsed = _parse_time(value)
    if parsed is None:
        return None
    return int(calendar.timegm(parsed.timetuple()))


def _canonical_rows(rows: Sequence[Mapping[str, Any]]) -> bytes:
    return json.dumps(
        [dict(row) for row in rows],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _rows_hash(rows: Sequence[Mapping[str, Any]]) -> str:
    return "sha256:" + hashlib.sha256(_canonical_rows(rows)).hexdigest()


def _normalise_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    start_epoch: int | None = None,
    end_epoch_exclusive: int | None = None,
) -> list[dict[str, Any]]:
    """Filter to [start,end), sort, and keep one row per timestamp."""
    by_time: dict[datetime, dict[str, Any]] = {}
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        parsed = _parse_time(raw.get("time") or raw.get("datetime") or raw.get("timestamp"))
        if parsed is None:
            continue
        if start_epoch is not None and end_epoch_exclusive is not None:
            row_epoch = _utc_epoch_text(parsed)
            if row_epoch is None or row_epoch < int(start_epoch) or row_epoch >= int(end_epoch_exclusive):
                continue
        elif parsed < start_dt or parsed >= end_dt_exclusive:
            continue
        row = dict(raw)
        row["time"] = _dt_text(parsed)
        by_time[parsed] = row
    return [by_time[key] for key in sorted(by_time)]


def _timeframe(mt5: Any, base_level: str) -> Any:
    mapping = {
        "1M": "TIMEFRAME_M1",
        "5M": "TIMEFRAME_M5",
        "15M": "TIMEFRAME_M15",
        "30M": "TIMEFRAME_M30",
        "60M": "TIMEFRAME_H1",
        "1H": "TIMEFRAME_H1",
        "4H": "TIMEFRAME_H4",
        "1D": "TIMEFRAME_D1",
    }
    name = mapping.get(str(base_level).strip().upper())
    if not name or not hasattr(mt5, name):
        raise Mt5BrokerError(f"unsupported MT5 base level: {base_level}")
    return getattr(mt5, name)


def _remaining(deadline: float) -> float:
    return max(0.0, float(deadline) - time.monotonic())


def _is_terminal_call_failed(error: object) -> bool:
    text = str(error or "").lower()
    return (
        TERMINAL_CALL_FAILED_TEXT in text
        or "terminal call" in text
        or _is_mt5_authorization_unavailable(error)
    )


def _mt5_error_parts(error: object) -> tuple[int | None, str]:
    if isinstance(error, (tuple, list)) and error:
        try:
            code = int(error[0])
        except (TypeError, ValueError):
            code = None
        return code, str(error[1] if len(error) > 1 else "")
    return None, str(error or "")


def _is_mt5_authorization_unavailable(error: object) -> bool:
    """Recognise the observed transport/authentication outage without logging in."""
    code, message = _mt5_error_parts(error)
    return code == -6 and "authorization failed" in message.lower()


def _terminal_info(mt5: Any) -> Any | None:
    try:
        return mt5.terminal_info()
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return None


def _bound_terminal_executable(mt5: Any, configured: str | Path) -> Path | None:
    """Bind AUTO once to the terminal which already passed initialize/identity."""
    if configured:
        candidate = Path(configured)
        return candidate.resolve() if candidate.is_file() else None
    return _executable_from_info(_terminal_info(mt5))


def _executable_from_info(info: Any) -> Path | None:
    raw = str(getattr(info, "path", "") or "").strip() if info is not None else ""
    if not raw:
        return None
    base = Path(raw)
    candidates = (
        (base,) if base.suffix.lower() == ".exe"
        else (base / "terminal64.exe", base / "terminal.exe")
    )
    return next((path.resolve() for path in candidates if path.is_file()), None)


def _terminal_connected(mt5: Any, bound_executable: Path | None) -> tuple[bool, object]:
    info = _terminal_info(mt5)
    error = mt5.last_error() if info is None else None
    # A missing connected field is unknown, never a positive health proof.
    if info is None or getattr(info, "connected", None) is not True:
        return False, error if error is not None else (None, "terminal_info.connected is not true")
    if bound_executable is not None:
        current = _executable_from_info(info)
        if current is None or os.path.normcase(str(current)) != os.path.normcase(str(bound_executable)):
            return False, (None, "terminal executable identity changed")
    return True, (1, "connected")


def _account_identity(mt5: Any) -> tuple[int, str] | None:
    """Keep login/server in memory only, so reconnect cannot switch accounts."""
    try:
        info = mt5.account_info()
        login = int(getattr(info, "login"))
        server = str(getattr(info, "server") or "")
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return None
    return (login, server) if login > 0 and server else None


def _is_bound_terminal_running(executable: Path) -> bool:
    """Match one running Windows process by its complete executable path."""
    if os.name != "nt" or not executable.is_file():
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    invalid = ctypes.c_void_p(-1).value
    if snapshot == invalid:
        return False

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    expected = os.path.normcase(str(executable.resolve()))
    found = False
    try:
        more = bool(kernel32.Process32FirstW(snapshot, ctypes.byref(entry)))
        while more:
            if entry.szExeFile.lower() == executable.name.lower():
                handle = kernel32.OpenProcess(0x1000, False, entry.th32ProcessID)
                if handle:
                    try:
                        size = wintypes.DWORD(32768)
                        buffer = ctypes.create_unicode_buffer(size.value)
                        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                            if os.path.normcase(str(Path(buffer.value).resolve())) == expected:
                                found = True
                                break
                    finally:
                        kernel32.CloseHandle(handle)
            more = bool(kernel32.Process32NextW(snapshot, ctypes.byref(entry)))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def _initialize_bound_mt5(
    mt5: Any,
    executable: Path,
    *,
    deadline: float,
    account_identity: tuple[int, str],
    delays: Sequence[float] = RUNTIME_RECONNECT_RETRY_DELAYS,
) -> int:
    """Reconnect only to one already-bound, still-running terminal."""
    attempt = 0
    while True:
        attempt += 1
        if not _is_bound_terminal_running(executable):
            raise Mt5BrokerConnectionUnavailable(
                f"bound MT5 terminal is not running: {executable}"
            )
        remaining = deadline - time.monotonic()
        if remaining <= BROKER_IDENTITY_RESERVE_SECONDS:
            raise Mt5BrokerConnectionUnavailable("bound MT5 reconnect deadline expired")
        timeout_ms = min(
            MAX_MT5_INITIALIZE_TIMEOUT_MS,
            max(1, int((remaining - BROKER_IDENTITY_RESERVE_SECONDS) * 1000)),
        )
        if mt5.initialize(str(executable), timeout=timeout_ms):
            connected, error = _terminal_connected(mt5, executable)
            current_account = _account_identity(mt5)
            if connected and current_account == account_identity:
                return attempt
            if connected:
                error = (None, "terminal account/server identity changed")
        else:
            error = mt5.last_error()
        try:
            mt5.shutdown()
        except Exception:
            pass
        if not _is_mt5_authorization_unavailable(error) or attempt > len(delays):
            raise Mt5BrokerConnectionUnavailable(f"bound MT5 reconnect failed: {error}")
        delay = float(delays[attempt - 1])
        if time.monotonic() + delay >= deadline:
            raise Mt5BrokerConnectionUnavailable(
                f"bound MT5 reconnect failed before deadline: {error}"
            )
        time.sleep(delay)


def _raw_value(raw: object, key: str, default: object = None) -> object:
    """Read a field from either a mapping or an MT5 structured-array row."""
    if isinstance(raw, Mapping):
        return raw.get(key, default)
    try:
        return raw[key]  # type: ignore[index]
    except (IndexError, KeyError, TypeError, ValueError):
        return default


def _fetch_request_rows(mt5: Any, request: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    symbol = str(request.get("symbol") or "")
    base_level = str(request.get("base_level") or "")
    start_dt = _parse_time(request.get("start"))
    end_dt = _parse_time(request.get("end"))
    chunk_timeout = max(0.05, float(request.get("chunk_timeout_seconds") or DEFAULT_BROKER_REQUEST_TIMEOUT))
    deadline = float(request.get("deadline_monotonic") or (time.monotonic() + chunk_timeout))
    start_epoch = int(request.get("start_epoch") if request.get("start_epoch") is not None else _local_epoch(start_dt))
    end_epoch = int(request.get("end_epoch") if request.get("end_epoch") is not None else _local_epoch(end_dt))
    chunk_days = max(1, int(request.get("chunk_days") or 14))
    if not symbol or start_dt is None or end_dt is None or end_dt <= start_dt:
        raise Mt5BrokerError("invalid broker request range")
    tf = _timeframe(mt5, base_level)
    if not mt5.symbol_select(symbol, True):
        error = mt5.last_error()
        if _is_terminal_call_failed(error):
            raise Mt5BrokerTerminalCallFailed(
                f"mt5_link_disconnected: MT5 symbol_select failed for {symbol}: {error}"
            )
        raise Mt5BrokerError(f"MT5 symbol_select failed for {symbol}: {error}")

    all_raw: list[object] = []
    cursor = start_dt
    attempt_count = 0
    active_started = time.monotonic()
    while cursor < end_dt:
        if _remaining(deadline) <= 0:
            raise Mt5BrokerTimeout(f"broker fetch deadline exceeded before {cursor}")
        chunk_end = min(cursor + timedelta(days=chunk_days), end_dt)
        chunk_deadline = min(deadline, time.monotonic() + chunk_timeout)
        status_cb = request.get("_status_cb")
        if callable(status_cb):
            status_cb(
                {
                    "event": "chunk_start",
                    "request_id": str(request.get("request_id") or ""),
                    "cycle_id": str(request.get("cycle_id") or ""),
                    "symbol": symbol,
                    "base_level": base_level,
                    "deadline_monotonic": chunk_deadline,
                    "chunk_start": _dt_text(cursor),
                    "chunk_end": _dt_text(chunk_end),
                }
            )
        while True:
            if _remaining(chunk_deadline) <= 0:
                raise Mt5BrokerTimeout(f"broker fetch deadline exceeded at {cursor}")
            attempt_count += 1
            try:
                rates = mt5.copy_rates_range(symbol, tf, cursor, chunk_end)
                error = mt5.last_error() if rates is None else None
                if rates is None and _is_terminal_call_failed(error):
                    if callable(status_cb):
                        status_cb(
                            {
                                "event": "terminal_call_failed",
                                "request_id": str(request.get("request_id") or ""),
                                "cycle_id": str(request.get("cycle_id") or ""),
                                "symbol": symbol,
                                "base_level": base_level,
                            }
                        )
                    raise Mt5BrokerTerminalCallFailed(f"MT5 copy_rates_range failed: {error}")
                if rates is None:
                    raise Mt5BrokerError(f"MT5 copy_rates_range failed: {error}")
                if _remaining(chunk_deadline) <= 0:
                    raise Mt5BrokerTimeout(f"broker fetch deadline exceeded after {cursor}")
                break
            except Mt5BrokerTimeout:
                raise
            except Mt5BrokerTerminalCallFailed:
                raise
            except Exception as exc:
                if _is_terminal_call_failed(exc):
                    if callable(status_cb):
                        status_cb(
                            {
                                "event": "terminal_call_failed",
                                "request_id": str(request.get("request_id") or ""),
                                "cycle_id": str(request.get("cycle_id") or ""),
                                "symbol": symbol,
                                "base_level": base_level,
                            }
                        )
                    raise Mt5BrokerTerminalCallFailed(str(exc)) from exc
                raise Mt5BrokerError(str(exc)) from exc
        if rates is not None:
            for raw in rates:
                all_raw.append(raw)
        if callable(status_cb):
            status_cb(
                {
                    "event": "chunk_done",
                    "more_chunks": chunk_end < end_dt,
                    "request_id": str(request.get("request_id") or ""),
                    "cycle_id": str(request.get("cycle_id") or ""),
                    "symbol": symbol,
                    "base_level": base_level,
                }
            )
        cursor = chunk_end

    converted: list[dict[str, Any]] = []
    for raw in all_raw:
        value = _raw_value(raw, "time")
        if isinstance(value, numbers.Real):
            dt = datetime.utcfromtimestamp(int(value))
        else:
            dt = _parse_time(value)
        if dt is None:
            continue
        try:
            volume = float(_raw_value(raw, "tick_volume", _raw_value(raw, "volume", 0)) or 0.0)
            converted.append({
                "time": _dt_text(dt),
                "open": float(_raw_value(raw, "open")),
                "high": float(_raw_value(raw, "high")),
                "low": float(_raw_value(raw, "low")),
                "close": float(_raw_value(raw, "close")),
                "volume": volume,
            })
        except (KeyError, TypeError, ValueError):
            continue
    rows = _normalise_rows(
        converted,
        start_dt=start_dt,
        end_dt_exclusive=end_dt,
        start_epoch=start_epoch,
        end_epoch_exclusive=end_epoch,
    )
    if not rows:
        raise Mt5BrokerError(f"No kline data for {symbol} on {base_level} in range")
    return rows, {
        "fetch_active_seconds": max(0.0, time.monotonic() - active_started),
        "fetch_attempt_count": int(attempt_count),
        "fetch_queue_seconds": 0.0,
        "timeout_phase": "",
    }


def _stage_path(
    stage_root: Path,
    cycle_id: str,
    stub: str,
    request_id: str,
    *,
    generation: int = 0,
    slot: int = 0,
    attempt: int = 0,
) -> Path:
    """Return a generation/request/slot/attempt-isolated stage path."""
    request_component = _safe_component(request_id)
    # Windows still has a MAX_PATH boundary for ordinary file APIs.  The
    # request id remains fully bound by the response/stage payload; the file
    # name uses a compact digest once the readable form would make the nested
    # cycle/stub directories exceed that boundary.
    if len(request_component) > 72:
        request_component = "r" + hashlib.sha256(str(request_id).encode("utf-8")).hexdigest()[:32]
    filename = (
        f"g{int(generation)}_s{int(slot)}_a{int(attempt)}_"
        f"{request_component}.json"
    )
    return (
        stage_root
        / _safe_component(cycle_id)
        / _safe_component(stub)
        / filename
    )


def _write_stage(
    *,
    stage_root: Path,
    request: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
) -> tuple[Path, str, int]:
    cycle_id = str(request.get("cycle_id") or "")
    stub = str(request.get("stub") or f"{request.get('symbol', '')}_{request.get('base_level', '')}")
    request_id = str(request.get("request_id") or "")
    generation = int(request.get("generation") or 0)
    slot = int(request.get("slot") or 0)
    attempt = int(request.get("attempt") or 0)
    start_value = _parse_time(request.get("start")) or datetime.min
    end_value = _parse_time(request.get("end")) or datetime.max
    start_epoch = int(request.get("start_epoch") if request.get("start_epoch") is not None else _local_epoch(start_value))
    end_epoch = int(request.get("end_epoch") if request.get("end_epoch") is not None else _local_epoch(end_value))
    path = _stage_path(
        stage_root,
        cycle_id,
        stub,
        request_id,
        generation=generation,
        slot=slot,
        attempt=attempt,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": BROKER_SCHEMA_VERSION,
        "cycle_id": cycle_id,
        "stub": stub,
        "request_id": request_id,
        "generation": generation,
        "slot": slot,
        "attempt": attempt,
        "symbol": str(request.get("symbol") or ""),
        "base_level": str(request.get("base_level") or ""),
        "start": str(request.get("start") or ""),
        "end": str(request.get("end") or ""),
        "start_epoch": start_epoch,
        "end_epoch": end_epoch,
        "rows": [dict(row) for row in rows],
        "row_count": len(rows),
        "sha256": _rows_hash(rows),
    }
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)
    return path, str(payload["sha256"]), len(rows)


def _broker_handle_request(
    mt5: Any,
    stage_root: Path,
    request: Mapping[str, Any],
) -> dict[str, Any]:
    started = time.monotonic()
    rows, metrics = _fetch_request_rows(mt5, request)
    queued_at = request.get("queued_at_monotonic")
    if isinstance(queued_at, (int, float)):
        metrics["fetch_queue_seconds"] = max(0.0, started - float(queued_at))
    path, digest, count = _write_stage(stage_root=stage_root, request=request, rows=rows)
    metrics.update({
        "stage_write_seconds": max(0.0, time.monotonic() - started - float(metrics.get("fetch_active_seconds") or 0.0)),
    })
    return {
        "kind": "broker_response",
        "schema_version": BROKER_RESPONSE_SCHEMA_VERSION,
        "cycle_id": str(request.get("cycle_id") or ""),
        "request_id": str(request.get("request_id") or ""),
        "rpc_id": str(request.get("rpc_id") or ""),
        "task_key": str(request.get("task_key") or ""),
        "generation": int(request.get("generation") or 0),
        "request_generation": int(request.get("generation") or 0),
        "slot": int(request.get("slot") or 0),
        "attempt": int(request.get("attempt") or 0),
        "stub": str(request.get("stub") or f"{request.get('symbol', '')}_{request.get('base_level', '')}"),
        "symbol": str(request.get("symbol") or ""),
        "base_level": str(request.get("base_level") or ""),
        "start": str(request.get("start") or ""),
        "end": str(request.get("end") or ""),
        "start_epoch": int(request.get("start_epoch") or 0),
        "end_epoch": int(request.get("end_epoch") or 0),
        "stage_path": str(path),
        "sha256": digest,
        "row_count": count,
        "timings": metrics,
        "request": _public_request(request),
        "final": True,
    }


def _load_mt5() -> Any:
    import MetaTrader5 as mt5  # type: ignore[import-not-found]

    return mt5


def _validate_terminal_files_dir(mt5: Any, configured: str | Path) -> None:
    expected_files_dir = Path(configured).resolve()
    info = mt5.terminal_info()
    actual_data_path = getattr(info, "data_path", None) if info is not None else None
    if not actual_data_path:
        raise Mt5BrokerError("MT5 terminal_info().data_path is unavailable")
    actual_files_dir = (Path(str(actual_data_path)) / "MQL5" / "Files").resolve()
    if os.path.normcase(str(actual_files_dir)) != os.path.normcase(str(expected_files_dir)):
        raise Mt5BrokerError(
            f"MT5 terminal files mismatch: expected {expected_files_dir}, got {actual_files_dir}"
        )


def _broker_identity(request: Mapping[str, Any], *, generation: int | None = None) -> dict[str, Any]:
    return {
        "generation": int(generation if generation is not None else request.get("generation") or 0),
        "request_generation": int(request.get("generation") or 0),
        "request_id": str(request.get("request_id") or ""),
        "rpc_id": str(request.get("rpc_id") or ""),
        "task_key": str(request.get("task_key") or ""),
        "slot": int(request.get("slot") or 0),
        "attempt": int(request.get("attempt") or 0),
        "cycle_id": str(request.get("cycle_id") or ""),
        "stub": str(request.get("stub") or f"{request.get('symbol', '')}_{request.get('base_level', '')}"),
        "symbol": str(request.get("symbol") or ""),
        "base_level": str(request.get("base_level") or ""),
    }


def _public_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Strip process-local callbacks before a response crosses the Pipe."""
    return {
        str(key): value
        for key, value in request.items()
        if not str(key).startswith("_") and not callable(value)
    }


def _broker_error_response(
    request: Mapping[str, Any],
    error_type: str,
    error: str,
    *,
    generation: int,
    terminal: bool = False,
) -> dict[str, Any]:
    payload = _broker_identity(request, generation=generation)
    payload.update({
        "kind": "broker_response",
        "schema_version": BROKER_RESPONSE_SCHEMA_VERSION,
        "error_type": str(error_type),
        "error": str(error),
        "request": _public_request(request),
        "final": True,
        "terminal": bool(terminal),
    })
    return payload


def _pipe_send(conn: Any, payload: Mapping[str, Any]) -> bool:
    try:
        conn.send(dict(payload))
        return True
    except (EOFError, OSError, ConnectionError, ValueError):
        return False


def _broker_process_entry(
    broker_conn: Any,
    stage_root: str,
    mt5_files_dir: str,
    mt5_terminal_executable: str,
    generation: int,
    startup_deadline_monotonic: float | None = None,
    startup_started_monotonic: float | None = None,
    bootstrap_log_path: str | None = None,
    minute_feed_root: str = "",
    minute_feed_symbols: Sequence[str] = (),
    minute_feed_session_id: str = "",
) -> None:
    """Single-session broker on one generation-scoped duplex pipe."""
    from mt5_sync_support.link_health import LinkHealth

    mt5 = None
    health = LinkHealth(minute_feed_root, minute_feed_session_id)
    health_state = "starting"
    health.update(health_state)
    bound_terminal: Path | None = None
    bound_account: tuple[int, str] | None = None
    current_generation = int(generation)
    started = float(startup_started_monotonic or time.monotonic())
    deadline = float(
        startup_deadline_monotonic
        if startup_deadline_monotonic is not None
        else started + DEFAULT_BROKER_START_TIMEOUT
    )
    log_path = str(
        bootstrap_log_path
        or (
            Path(stage_root)
            / "_bootstrap"
            / f"standalone-{os.getpid()}-g{current_generation}.jsonl"
        )
    )
    current_phase = "process_spawn"

    def bootstrap_record(event: str, **fields: Any) -> None:
        _append_bootstrap_log(log_path, {
            "event": str(event),
            "generation": current_generation,
            "pid": os.getpid(),
            "phase": current_phase,
            "elapsed_seconds": round(max(0.0, time.monotonic() - started), 6),
            **fields,
        })

    def bootstrap_phase(phase: str) -> None:
        nonlocal current_phase
        current_phase = str(phase)
        payload = {
            "kind": "bootstrap_phase",
            "generation": current_generation,
            "pid": os.getpid(),
            "phase": current_phase,
            "elapsed_seconds": round(max(0.0, time.monotonic() - started), 6),
        }
        bootstrap_record("phase")
        _pipe_send(broker_conn, payload)

    def health_update(status: str) -> None:
        nonlocal health_state
        health_state = str(status)
        health.update(health_state)

    try:
        bootstrap_record("process_entry")
        bootstrap_phase("import_mt5")
        mt5 = _load_mt5()
        bootstrap_phase("initialize")
        initialize_budget = (
            deadline - time.monotonic() - BROKER_IDENTITY_RESERVE_SECONDS
        )
        if initialize_budget <= 0:
            raise Mt5BrokerTimeout(
                "broker startup deadline expired before MT5 initialize"
            )
        initialize_timeout_ms = min(
            MAX_MT5_INITIALIZE_TIMEOUT_MS,
            max(1, int(initialize_budget * 1000)),
        )
        bootstrap_record(
            "initialize_call",
            initialize_timeout_ms=initialize_timeout_ms,
            terminal_mode="explicit" if mt5_terminal_executable else "auto",
        )
        initialized = (
            mt5.initialize(
                mt5_terminal_executable,
                timeout=initialize_timeout_ms,
            )
            if mt5_terminal_executable
            else mt5.initialize(timeout=initialize_timeout_ms)
        )
        if not initialized:
            initialize_error = mt5.last_error()
            if _is_mt5_authorization_unavailable(initialize_error):
                health_update("disconnected")
            raise Mt5BrokerError(f"MT5 initialize failed: {initialize_error}")
        bootstrap_phase("terminal_identity")
        if mt5_files_dir:
            _validate_terminal_files_dir(mt5, mt5_files_dir)
        bound_terminal = _bound_terminal_executable(mt5, mt5_terminal_executable)
        if minute_feed_root and minute_feed_symbols:
            if bound_terminal is None:
                raise Mt5BrokerConnectionUnavailable(
                    "mt5_link_disconnected: verified terminal executable is unavailable"
                )
            connected, connection_error = _terminal_connected(mt5, bound_terminal)
            if not connected:
                raise Mt5BrokerConnectionUnavailable(
                    f"mt5_link_disconnected: initial terminal link unavailable: {connection_error}"
                )
            bound_account = _account_identity(mt5)
            if bound_account is None:
                raise Mt5BrokerConnectionUnavailable(
                    "mt5_link_disconnected: terminal account/server identity is unavailable"
                )
            health_update("connected")
        if time.monotonic() >= deadline:
            raise Mt5BrokerTimeout(
                "broker startup deadline expired during terminal identity validation"
            )
        current_phase = "ready"
        bootstrap_record("ready")
        if not _pipe_send(broker_conn, {"kind": "ready", "generation": current_generation}):
            return
        root = Path(stage_root)
        minute_feed = None
        if minute_feed_root and minute_feed_symbols:
            from mt5_sync_support.minute_feed import MinuteFeedPublisher

            minute_feed = MinuteFeedPublisher(
                minute_feed_root, minute_feed_symbols,
                generation=current_generation,
                session_id=minute_feed_session_id,
            )

        def ensure_minute_connection(*, during_fetch: bool = False) -> None:
            if minute_feed is None:
                return
            connected, error = _terminal_connected(mt5, bound_terminal)
            current_account = _account_identity(mt5) if connected else None
            if connected and current_account == bound_account:
                health_update("connected")
                return
            if connected:
                error = (None, "terminal account/server identity changed")
            health_update("disconnected")
            bootstrap_record("mt5_link_disconnected", error=str(error))
            if during_fetch:
                # Never splice chunks from different sessions. The supervisor
                # can retry the whole request on a new verified generation.
                raise Mt5BrokerTerminalCallFailed("mt5_link_disconnected: fetch session lost")
            if bound_terminal is None:
                health_update("unavailable")
                raise Mt5BrokerConnectionUnavailable(
                    "mt5_link_disconnected: no verified terminal executable for reconnect"
                )
            health_update("reconnecting")
            try:
                mt5.shutdown()
            except Exception:
                pass
            try:
                attempts = _initialize_bound_mt5(
                    mt5,
                    bound_terminal,
                    deadline=time.monotonic() + RUNTIME_RECONNECT_TIMEOUT_SECONDS,
                    account_identity=bound_account,
                )
                if mt5_files_dir:
                    _validate_terminal_files_dir(mt5, mt5_files_dir)
            except BaseException as exc:
                health_update("unavailable")
                raise Mt5BrokerConnectionUnavailable(
                    f"mt5_link_disconnected: reconnect failed: {type(exc).__name__}: {exc}"
                ) from exc
            bootstrap_record(
                "mt5_link_reconnected",
                attempts=attempts,
                terminal_executable=str(bound_terminal),
            )
            health_update("connected")

        def poll_minute_feed(*, during_fetch: bool = False) -> None:
            if minute_feed is None or not minute_feed.due():
                return
            try:
                ensure_minute_connection(during_fetch=during_fetch)
                minute_feed.poll(mt5, yield_to_request=broker_conn.poll)
                ensure_minute_connection(during_fetch=during_fetch)
            except Exception as exc:
                bootstrap_record(
                    "minute_feed_error", error_type=type(exc).__name__, error=str(exc)
                )
                if isinstance(exc, (Mt5BrokerConnectionUnavailable, Mt5BrokerTerminalCallFailed)):
                    raise
        while True:
            try:
                if minute_feed is not None and not broker_conn.poll(0.25):
                    poll_minute_feed()
                    continue
                request = broker_conn.recv()
            except (EOFError, OSError, ConnectionError, ValueError):
                break
            if not isinstance(request, Mapping):
                continue
            if str(request.get("op") or "") == "shutdown":
                break
            if minute_feed is not None and request.get("op") == "minute_ping":
                poll_minute_feed()
                if not _pipe_send(broker_conn, {"kind": "minute_pong", "generation": current_generation}):
                    break
                continue
            if str(request.get("op") or "") != "fetch":
                continue
            request = dict(request)
            identity = _broker_identity(request, generation=current_generation)
            if not _pipe_send(broker_conn, {"kind": "broker_event", "event": "request_start", **identity}):
                break
            def _status(event: Mapping[str, Any]) -> None:
                if event.get("event") == "terminal_call_failed":
                    health_update("disconnected")
                else:
                    ensure_minute_connection(during_fetch=True)
                payload = {"kind": "broker_event", **identity, **dict(event)}
                payload.update({
                    "generation": current_generation,
                    "request_generation": int(request.get("generation") or 0),
                    "request_id": str(request.get("request_id") or ""),
                    "rpc_id": str(request.get("rpc_id") or ""),
                    "task_key": str(request.get("task_key") or ""),
                    "slot": int(request.get("slot") or 0),
                    "attempt": int(request.get("attempt") or 0),
                })
                _pipe_send(broker_conn, payload)
                # A short quote probe must not pay for six minute-history loads
                # inside its chunk deadline. Poll between longer fetch chunks.
                if event.get("event") == "chunk_done" and event.get("more_chunks"):
                    poll_minute_feed(during_fetch=True)
            request["_status_cb"] = _status
            terminal = False
            try:
                response = _broker_handle_request(mt5, root, request)
                response.update(_broker_identity(request, generation=current_generation))
                response["generation"] = current_generation
                response["request_generation"] = int(request.get("generation") or 0)
                _pipe_send(broker_conn, {"kind": "broker_event", "event": "request_done", **identity, "timings": response.get("timings"), "row_count": response.get("row_count")})
            except BaseException as exc:
                terminal = isinstance(exc, Mt5BrokerTerminalCallFailed)
                if terminal:
                    health_update("disconnected")
                _pipe_send(broker_conn, {"kind": "broker_event", "event": "error", **identity, "error_type": type(exc).__name__, "error": str(exc), "terminal": terminal})
                response = _broker_error_response(request, type(exc).__name__, str(exc), generation=current_generation, terminal=terminal)
            response["terminal"] = bool(terminal)
            response["final"] = True
            if not _pipe_send(broker_conn, response):
                break
            if terminal:
                # A terminal-call failure invalidates this session.  Never
                # consume another request on the same generation pipe.
                break
            poll_minute_feed()
    except BaseException as exc:
        if isinstance(exc, Mt5BrokerConnectionUnavailable):
            health_update("unavailable")
        error_traceback = traceback.format_exc()
        bootstrap_record(
            "error",
            error_type=type(exc).__name__,
            error=str(exc),
            traceback=error_traceback,
        )
        _pipe_send(broker_conn, {
            "kind": "ready",
            "ready": False,
            "generation": current_generation,
            "pid": os.getpid(),
            "phase": current_phase,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "traceback": error_traceback,
            "bootstrap_log_path": log_path,
        })
    finally:
        if health_state not in {"unavailable", "disconnected"}:
            health_update("stopped")
        try:
            broker_conn.close()
        except Exception:
            pass
        if mt5 is not None:
            try:
                mt5.shutdown()
            except Exception:
                pass
        bootstrap_record("process_exit")


def _cleanup_stage_worker(stage_root: str, cycle_id: str, orphan_paths: Sequence[str]) -> None:
    """Best-effort stage/tmp/orphan cleanup in an isolated killable process."""
    # This function intentionally runs outside the router parent.  A stalled
    # filesystem operation must never re-enter the parent deadline loop.
    cycle_path = Path(stage_root) / _safe_component(cycle_id)
    try:
        cycle_root = cycle_path.resolve()
    except Exception:
        cycle_root = cycle_path
    for raw in orphan_paths:
        try:
            path = Path(str(raw)).resolve()
            path.relative_to(cycle_root)
            if path.is_file() or path.is_symlink():
                path.unlink()
            elif path.exists():
                shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass
    try:
        shutil.rmtree(cycle_path, ignore_errors=True)
    except Exception:
        pass


class Mt5BrokerClient:
    """Worker-side router client; it never imports MetaTrader5."""

    def __init__(
        self,
        *,
        stage_root: str | Path,
        cycle_id: str,
        worker_conn: Any = None,
        generation: int = 0,
        slot: int = 0,
        task_key: str = "",
        phase_sender: Any = None,
        request_timeout_seconds: float = DEFAULT_BROKER_REQUEST_TIMEOUT,
        restart_count: int = 0,
        **_legacy: Any,
    ) -> None:
        self.worker_conn = worker_conn
        self.generation = int(generation)
        self.slot = int(slot)
        self.task_key = str(task_key or "")
        self.phase_sender = phase_sender
        self.stage_root = str(stage_root)
        self.cycle_id = str(cycle_id)
        self.request_timeout_seconds = float(request_timeout_seconds)
        self.restart_count = int(restart_count)
        self.last_timings: dict[str, Any] = {}
        self.last_response: dict[str, Any] = {}
        self._nonce = uuid.uuid4().hex
        self._request_counter = 0

    def _emit_phase(self, phase: str, token: str = "") -> None:
        sender = self.phase_sender
        if callable(sender):
            try:
                sender(str(phase), request_id=str(token or ""))
            except Exception:
                pass

    def fetch_rows(
        self,
        symbol: str,
        base_level: str,
        start_dt: datetime,
        end_dt_exclusive: datetime,
        chunk_days: int = 14,
        *,
        request_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        if self.worker_conn is None:
            raise Mt5BrokerError("broker router worker pipe is unavailable")
        timeout = self.request_timeout_seconds if timeout_seconds is None else float(timeout_seconds)
        span_seconds = max(1.0, (end_dt_exclusive - start_dt).total_seconds())
        chunk_span_seconds = max(1.0, float(chunk_days) * 86400.0)
        chunk_count = max(1, int((span_seconds + chunk_span_seconds - 1) // chunk_span_seconds))
        request_timeout = max(0.05, timeout * chunk_count)
        self._request_counter += 1
        nonce = f"{self._nonce}-{self._request_counter}-{uuid.uuid4().hex[:8]}"
        rpc_id = uuid.uuid4().hex
        task_key = self.task_key or f"{symbol}:{base_level}"
        started = time.monotonic()
        request = {
            "kind": "fetch_rpc",
            "op": "fetch",
            "rpc_id": rpc_id,
            "generation": self.generation,
            "request_id": str(request_id or f"{self.cycle_id}:{task_key}:attempt0:slot{self.slot}:{nonce}"),
            "task_key": task_key,
            "slot": self.slot,
            "attempt": 0,
            "cycle_id": self.cycle_id,
            "stub": f"{symbol}_{base_level}",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "start": _dt_text(start_dt),
            "end": _dt_text(end_dt_exclusive),
            "start_epoch": _local_epoch(start_dt),
            "end_epoch": _local_epoch(end_dt_exclusive),
            "chunk_days": int(chunk_days),
            "chunk_timeout_seconds": max(0.05, timeout),
            "deadline_monotonic": started + request_timeout,
            "queued_at_monotonic": started,
            "nonce": nonce,
        }
        self._emit_phase("fetch", request["request_id"])
        response: Mapping[str, Any] | None = None
        try:
            try:
                self.worker_conn.send(request)
            except (EOFError, OSError, ConnectionError, ValueError) as exc:
                raise Mt5BrokerError(f"broker router worker pipe failed: {exc}") from exc
            # The parent router owns the authoritative queued/chunk/outer
            # deadlines.  A worker-local wall clock cannot include time spent
            # waiting behind another RPC without racing the parent: the
            # worker would abandon its request while the broker is still
            # executing it, leaving an unowned terminal call.  Keep polling
            # until the parent sends a final response (or closes the pipe);
            # the router is responsible for emitting that response on every
            # success, error, timeout, restart failure, or worker teardown.
            while True:
                try:
                    if not self.worker_conn.poll(0.5):
                        continue
                    item = self.worker_conn.recv()
                except (EOFError, OSError, ConnectionError, ValueError) as exc:
                    raise Mt5BrokerError(f"broker router response pipe failed: {exc}") from exc
                if not isinstance(item, Mapping):
                    continue
                if str(item.get("kind") or "") != "broker_response":
                    continue
                if str(item.get("rpc_id") or "") != rpc_id:
                    continue
                response = item
                break
            if response is None:
                raise Mt5BrokerTimeout(f"broker request timed out after {request_timeout:g}s")
            self.last_response = dict(response)
            error_type = str(response.get("error_type") or "")
            if response.get("error"):
                if error_type == Mt5BrokerTimeout.__name__:
                    raise Mt5BrokerTimeout(str(response["error"]))
                if error_type == Mt5BrokerTerminalCallFailed.__name__:
                    raise Mt5BrokerTerminalCallFailed(str(response["error"]))
                raise Mt5BrokerError(str(response["error"]))
            timings = response.get("timings")
            self.last_timings = dict(timings) if isinstance(timings, Mapping) else {}
            self.last_timings.setdefault("fetch_queue_seconds", max(0.0, started - float(request.get("queued_at_monotonic") or started)))
            self.last_timings.setdefault("fetch_active_seconds", max(0.0, time.monotonic() - started))
            effective_request = response.get("request") if isinstance(response.get("request"), Mapping) else request
            # Stage validation (file read, JSON decode, normalization, hash,
            # and unlink) is a separate bounded phase.  The parent arms its
            # watchdog when this successful response is sent; do not leave
            # the worker labelled as an unbounded fetch while it validates a
            # potentially large stage file.
            self._emit_phase("stage_read", str(response.get("request_id") or request.get("request_id") or ""))
            return self._read_stage(effective_request, response)
        finally:
            # Every receipt probe/fetch, including exceptions and cache hits,
            # returns the worker's phase to analysis before any next output.
            self._emit_phase("analysis", "")

    fetch = fetch_rows
    fetch_mt5_klines_chunked = fetch_rows

    def _read_stage(self, request: Mapping[str, Any], response: Mapping[str, Any]) -> list[dict[str, Any]]:
        required_response = {
            "schema_version", "cycle_id", "request_id", "stub", "symbol", "base_level",
            "start", "end", "start_epoch", "end_epoch", "stage_path", "sha256",
            "row_count", "timings",
        }
        missing_response = sorted(key for key in required_response if key not in response)
        if missing_response:
            raise Mt5BrokerStageError(f"broker response missing fields: {','.join(missing_response)}")
        if str(response.get("schema_version") or "") != BROKER_RESPONSE_SCHEMA_VERSION:
            raise Mt5BrokerStageError("broker response schema mismatch")
        if not isinstance(response.get("timings"), Mapping):
            raise Mt5BrokerStageError("broker response timings are invalid")
        path = Path(str(response.get("stage_path") or "")).resolve()
        root = Path(self.stage_root).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise Mt5BrokerStageError("stage path escapes broker stage root") from exc
        expected_path = _stage_path(
            root,
            str(request.get("cycle_id") or self.cycle_id),
            str(request.get("stub") or f"{request.get('symbol', '')}_{request.get('base_level', '')}"),
            str(request.get("request_id") or ""),
            generation=int(request.get("generation") or response.get("generation") or 0),
            slot=int(request.get("slot") or response.get("slot") or 0),
            attempt=int(request.get("attempt") or response.get("attempt") or 0),
        ).resolve()
        if path != expected_path:
            raise Mt5BrokerStageError("broker stage path binding mismatch")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise Mt5BrokerStageError(f"unable to read broker stage: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise Mt5BrokerStageError("broker stage payload is not an object")
        required_stage = {
            "schema_version", "cycle_id", "request_id", "stub", "symbol", "base_level",
            "start", "end", "start_epoch", "end_epoch", "generation", "slot", "attempt",
            "rows", "row_count", "sha256",
        }
        missing_stage = sorted(key for key in required_stage if key not in payload)
        if missing_stage:
            raise Mt5BrokerStageError(f"broker stage missing fields: {','.join(missing_stage)}")
        bindings = {
            "schema_version": BROKER_SCHEMA_VERSION,
            "cycle_id": request.get("cycle_id") or self.cycle_id,
            "request_id": request["request_id"],
            "stub": request.get("stub") or f"{request.get('symbol', '')}_{request.get('base_level', '')}",
            "symbol": request["symbol"],
            "base_level": request["base_level"],
            "start": request["start"],
            "end": request["end"],
            "generation": int(request.get("generation") or response.get("generation") or 0),
            "slot": int(request.get("slot") if request.get("slot") is not None else response.get("slot") or 0),
            "attempt": int(request.get("attempt") if request.get("attempt") is not None else response.get("attempt") or 0),
            "start_epoch": int(request.get("start_epoch") if request.get("start_epoch") is not None else _local_epoch(_parse_time(request["start"]) or datetime.min)),
            "end_epoch": int(request.get("end_epoch") if request.get("end_epoch") is not None else _local_epoch(_parse_time(request["end"]) or datetime.max)),
        }
        for key, expected in bindings.items():
            if str(payload.get(key) or "") != str(expected or ""):
                raise Mt5BrokerStageError(f"broker stage binding mismatch: {key}")
            if key != "schema_version" and key in response and str(response.get(key) or "") != str(expected or ""):
                raise Mt5BrokerStageError(f"broker response binding mismatch: {key}")
        rows = payload.get("rows")
        if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
            raise Mt5BrokerStageError("broker stage rows are invalid")
        normalized = _normalise_rows(
            [dict(row) for row in rows],
            start_dt=_parse_time(request["start"]) or datetime.min,
            end_dt_exclusive=_parse_time(request["end"]) or datetime.max,
            start_epoch=int(bindings["start_epoch"]),
            end_epoch_exclusive=int(bindings["end_epoch"]),
        )
        if normalized != [dict(row) for row in rows]:
            raise Mt5BrokerStageError("broker stage rows are not sorted/deduplicated in range")
        digest = _rows_hash(normalized)
        if str(payload.get("sha256") or "") != digest or str(response.get("sha256") or "") != digest:
            raise Mt5BrokerStageError("broker stage hash mismatch")
        if type(payload.get("row_count")) is not int or type(response.get("row_count")) is not int:
            raise Mt5BrokerStageError("broker stage row count is invalid")
        if payload["row_count"] != len(normalized) or response["row_count"] != len(normalized):
            raise Mt5BrokerStageError("broker stage row count mismatch")
        try:
            path.unlink()
        except OSError:
            pass
        return normalized


class Mt5BrokerSupervisor:
    """Own one generation-scoped broker Pipe; parent/router owns worker Pipes."""

    def __init__(
        self,
        *,
        mt5_files_dir: str | Path | None = None,
        mt5_terminal_executable: str | Path | None = None,
        stage_root: str | Path,
        cycle_id: str | None = None,
        request_timeout_seconds: float = DEFAULT_BROKER_REQUEST_TIMEOUT,
        start_timeout_seconds: float = DEFAULT_BROKER_START_TIMEOUT,
        max_slots: int = 3,
        minute_feed_root: str | Path | None = None,
        minute_feed_symbols: Sequence[str] = (),
        minute_feed_session_id: str = "",
    ) -> None:
        del max_slots
        self.mt5_files_dir = str(mt5_files_dir or "")
        self.mt5_terminal_executable = str(mt5_terminal_executable or "")
        self.stage_root = Path(stage_root)
        self.cycle_id = cycle_id or datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
        self.request_timeout_seconds = float(request_timeout_seconds)
        self.start_timeout_seconds = float(start_timeout_seconds)
        self.minute_feed_root = str(minute_feed_root or "")
        self.minute_feed_symbols = tuple(
            dict.fromkeys(str(item) for item in minute_feed_symbols if str(item))
        )
        self.minute_feed_session_id = str(minute_feed_session_id or "")
        if self.minute_feed_root and not self.minute_feed_session_id:
            raise ValueError("minute feed requires a scheduler session id")
        if (
            not math.isfinite(self.start_timeout_seconds)
            or self.start_timeout_seconds <= 0
        ):
            raise ValueError(
                "broker start_timeout_seconds must be a finite positive value"
            )
        self._context = mp.get_context("spawn")
        self.process = None
        self.client: Mt5BrokerClient | None = None
        self.restart_count = 0
        self._generation = 0
        self._broker_parent = None
        self._broker_child = None
        self.bootstrap_diagnostics: dict[str, Any] = {}

    def _bootstrap_log_path(self) -> Path:
        return (
            self.stage_root
            / "_bootstrap"
            / f"{_safe_component(self.cycle_id)}-g{self.generation}.jsonl"
        )

    @property
    def generation(self) -> int:
        return int(self._generation)

    @property
    def is_alive(self) -> bool:
        try:
            return bool(self.process is not None and self.process.is_alive())
        except (OSError, ValueError):
            return False

    def router_channels(self) -> dict[str, Any]:
        return {
            "stage_root": str(self.stage_root),
            "cycle_id": self.cycle_id,
            "generation": self.generation,
            "request_timeout_seconds": self.request_timeout_seconds,
        }

    def start(self) -> Mt5BrokerClient:
        if self.is_alive and self._broker_parent is not None and self.client is not None:
            return self.client
        # Never overwrite a dead generation's Process/Pipe handles in place.
        # Close them and advance the generation before creating a replacement.
        if self.process is not None and not self.is_alive:
            dead_process = self.process
            self._close_generation_pipe()
            try:
                dead_process.join(timeout=0.2)
            except (OSError, ValueError, AttributeError):
                pass
            try:
                dead_process.close()
            except (OSError, ValueError, AttributeError):
                pass
            self.process = None
            self.client = None
            self._generation += 1
            self.restart_count = self._generation
        startup_started = time.monotonic()
        startup_deadline = startup_started + self.start_timeout_seconds
        self.stage_root.mkdir(parents=True, exist_ok=True)
        bootstrap_log_path = self._bootstrap_log_path()
        self.bootstrap_diagnostics = {
            "status": "starting",
            "generation": self.generation,
            "phase": "process_spawn",
            "pid": None,
            "elapsed_seconds": 0.0,
            "exitcode": None,
            "bootstrap_log_path": str(bootstrap_log_path),
        }
        parent_conn, child_conn = self._context.Pipe(duplex=True)
        process = self._context.Process(
            target=_broker_process_entry,
            args=(
                child_conn,
                str(self.stage_root),
                self.mt5_files_dir,
                self.mt5_terminal_executable,
                self.generation,
                startup_deadline,
                startup_started,
                str(bootstrap_log_path),
                self.minute_feed_root,
                self.minute_feed_symbols,
                self.minute_feed_session_id,
            ),
            name=f"mt5-broker-{self.cycle_id}-g{self.generation}",
        )
        try:
            process.start()
        except Exception as exc:
            elapsed = max(0.0, time.monotonic() - startup_started)
            self.bootstrap_diagnostics.update({
                "status": "failed",
                "elapsed_seconds": round(elapsed, 6),
                "error_type": type(exc).__name__,
                "error": str(exc),
            })
            try:
                parent_conn.close(); child_conn.close(); process.close()
            except Exception:
                pass
            raise Mt5BrokerError(
                "broker process spawn failed: "
                f"{type(exc).__name__}: {exc} "
                f"(phase=process_spawn, pid=None, elapsed={elapsed:.3f}s, "
                f"exitcode=None, log={bootstrap_log_path})"
            ) from exc
        child_conn.close()
        self.process = process
        self._broker_parent = parent_conn
        last_phase = "process_spawn"
        self.bootstrap_diagnostics["pid"] = getattr(process, "pid", None)

        def process_state() -> tuple[int | None, bool, int | None]:
            pid = getattr(process, "pid", None)
            try:
                alive = bool(process.is_alive())
            except (OSError, ValueError, AttributeError):
                alive = False
            try:
                exitcode = process.exitcode
            except (OSError, ValueError, AttributeError):
                exitcode = None
            return pid, alive, exitcode

        def capture_diagnostics(
            status: str,
            *,
            phase: str | None = None,
            error_type: str = "",
            error: str = "",
        ) -> None:
            pid, alive, exitcode = process_state()
            self.bootstrap_diagnostics = {
                "status": str(status),
                "generation": self.generation,
                "phase": str(phase or last_phase),
                "pid": pid,
                "alive": alive,
                "elapsed_seconds": round(
                    max(0.0, time.monotonic() - startup_started), 6
                ),
                "exitcode": exitcode,
                "bootstrap_log_path": str(bootstrap_log_path),
            }
            if error_type:
                self.bootstrap_diagnostics["error_type"] = str(error_type)
            if error:
                self.bootstrap_diagnostics["error"] = str(error)

        def failure_detail(*, phase: str | None = None) -> str:
            pid, _alive, exitcode = process_state()
            elapsed = max(0.0, time.monotonic() - startup_started)
            return (
                f"phase={phase or last_phase}, pid={pid}, elapsed={elapsed:.3f}s, "
                f"exitcode={exitcode}, log={bootstrap_log_path}"
            )

        payload: Mapping[str, Any] | None = None
        while payload is None:
            remaining = startup_deadline - time.monotonic()
            if remaining <= 0:
                detail = failure_detail()
                capture_diagnostics(
                    "timed_out",
                    error_type=Mt5BrokerTimeout.__name__,
                    error="broker start timed out",
                )
                self.stop(force=True)
                raise Mt5BrokerTimeout(f"broker start timed out ({detail})")
            try:
                if parent_conn.poll(min(0.1, remaining)):
                    item = parent_conn.recv()
                    if not isinstance(item, Mapping):
                        detail = failure_detail()
                        capture_diagnostics(
                            "failed",
                            error_type=Mt5BrokerError.__name__,
                            error="broker bootstrap returned a non-mapping payload",
                        )
                        self.stop(force=False)
                        raise Mt5BrokerError(
                            f"broker bootstrap returned a non-mapping payload "
                            f"({detail})"
                        )
                    if int(item.get("generation", -1)) != self.generation:
                        detail = failure_detail(
                            phase=str(item.get("phase") or last_phase)
                        )
                        capture_diagnostics(
                            "failed",
                            phase=str(item.get("phase") or last_phase),
                            error_type=Mt5BrokerError.__name__,
                            error="broker bootstrap generation mismatch",
                        )
                        self.stop(force=False)
                        raise Mt5BrokerError(
                            f"broker bootstrap generation mismatch ({detail})"
                        )
                    if item.get("kind") == "bootstrap_phase":
                        last_phase = str(item.get("phase") or last_phase)
                        capture_diagnostics("starting")
                        continue
                    payload = item
                    break
            except (EOFError, OSError, ConnectionError, ValueError) as exc:
                detail = failure_detail()
                capture_diagnostics(
                    "failed",
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                self.stop(force=False)
                raise Mt5BrokerError(
                    f"broker bootstrap pipe failed: {type(exc).__name__}: {exc} "
                    f"({detail})"
                ) from exc
            _pid, alive, exitcode = process_state()
            if not alive:
                detail = failure_detail()
                capture_diagnostics(
                    "failed",
                    error_type=Mt5BrokerError.__name__,
                    error="broker process exited before readiness",
                )
                self.stop(force=False)
                raise Mt5BrokerError(
                    "broker process exited before readiness "
                    f"({detail}, observed_exitcode={exitcode})"
                )

        if payload.get("kind") != "ready" or payload.get("ready", True) is False:
            last_phase = str(payload.get("phase") or last_phase)
            error_type = str(payload.get("error_type") or "Mt5BrokerError")
            error = str(payload.get("error") or "broker bootstrap rejected readiness")
            detail = failure_detail()
            capture_diagnostics(
                "failed",
                phase=last_phase,
                error_type=error_type,
                error=error,
            )
            # The child has already entered its finally/shutdown path.  Give
            # the SDK a bounded grace period instead of immediately killing
            # the process that just reported a structured startup failure.
            self.stop(force=False)
            raise Mt5BrokerError(
                f"broker bootstrap failed: {error_type}: {error} ({detail})"
            )
        last_phase = "ready"
        capture_diagnostics("ready")
        self.client = Mt5BrokerClient(
            stage_root=self.stage_root,
            cycle_id=self.cycle_id,
            generation=self.generation,
            request_timeout_seconds=self.request_timeout_seconds,
            restart_count=self.restart_count,
        )
        return self.client

    def submit(self, request: Mapping[str, Any]) -> None:
        if self._broker_parent is None or not self.is_alive:
            raise Mt5BrokerError("broker generation pipe is unavailable")
        self._broker_parent.send(dict(request))

    def poll_broker_messages(self) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        conn = self._broker_parent
        if conn is None:
            return messages
        while True:
            try:
                if not conn.poll():
                    break
                payload = conn.recv()
            except (EOFError, OSError, ConnectionError, ValueError):
                break
            if isinstance(payload, Mapping):
                messages.append(dict(payload))
        return messages

    def _close_generation_pipe(self) -> None:
        for conn_name in ("_broker_parent", "_broker_child"):
            conn = getattr(self, conn_name, None)
            if conn is not None:
                try:
                    conn.close()
                except (OSError, ValueError):
                    pass
                setattr(self, conn_name, None)

    def restart(self, *, graceful: bool = False) -> Mt5BrokerClient:
        """Replace the broker generation with a fresh duplex Pipe.

        Normal fetch/chunk deadline paths use a hard stop because the MT5 C
        call may be stuck.  A terminal-call failure is different: the broker
        process has already sent its final error and is running its own
        ``shutdown``/pipe-close cleanup.  Give that path a bounded graceful
        join first; :meth:`stop` still escalates to terminate/kill if the
        process does not exit in time.
        """
        if graceful:
            return self.restart_after_terminal()
        self.stop(force=True)
        self._generation += 1
        self.restart_count = self._generation
        return self.start()

    def restart_after_terminal(self) -> Mt5BrokerClient:
        """Join a terminal-failed broker without sending on its closed Pipe."""
        process = self.process
        if process is not None:
            try:
                process.join(timeout=3.0)
            except (OSError, ValueError, AttributeError):
                pass
            try:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=1.0)
            except (OSError, ValueError, AttributeError):
                pass
            try:
                if process.is_alive():
                    process.kill()
                    process.join(timeout=1.0)
            except (OSError, ValueError, AttributeError):
                pass
            try:
                process.close()
            except (OSError, ValueError, AttributeError):
                pass
        self.process = None
        self.client = None
        self._close_generation_pipe()
        self._generation += 1
        self.restart_count = self._generation
        return self.start()

    def stop(self, *, force: bool = False) -> None:
        process = self.process
        conn = self._broker_parent
        if process is None:
            self._close_generation_pipe()
            self.client = None
            return
        if not force and self.is_alive and conn is not None:
            try:
                conn.send({"op": "shutdown", "generation": self.generation})
            except (EOFError, OSError, ConnectionError, ValueError):
                # The child may already have closed its generation pipe while
                # running MT5 shutdown (notably after a terminal-call error).
                # A failed polite signal is not permission to kill it
                # immediately; the bounded join below is the grace period.
                pass
        if force and self.is_alive:
            try:
                process.terminate()
            except (OSError, ValueError):
                pass
        try:
            process.join(timeout=3.0)
        except (OSError, ValueError, AttributeError):
            pass
        try:
            if process.is_alive():
                process.kill()
                process.join(timeout=2.0)
        except (AttributeError, OSError, ValueError):
            pass
        try:
            process.close()
        except (OSError, ValueError, AttributeError):
            pass
        self.process = None
        self.client = None
        self._close_generation_pipe()

    def cleanup_stage_files(
        self,
        *,
        orphan_paths: Sequence[str] = (),
        timeout_seconds: float = DEFAULT_BROKER_CLEANUP_TIMEOUT,
    ) -> dict[str, Any]:
        """Clean stage/tmp/orphan files in an isolated killable process.

        The router parent never touches a stage path after a timeout.  It
        records opaque strings and delegates all filesystem work to this child;
        a stuck filesystem call is escalated without blocking the cycle.
        """
        orphan_list = [str(path) for path in orphan_paths]
        context = mp.get_context("spawn")
        process = context.Process(
            target=_cleanup_stage_worker,
            args=(str(self.stage_root), str(self.cycle_id), orphan_list),
            name=f"mt5-stage-cleanup-{self.cycle_id}",
        )
        started = time.monotonic()
        try:
            process.start()
        except Exception as exc:
            try:
                process.close()
            except Exception:
                pass
            return {
                "cleanup_timeout": False,
                "cleanup_error": f"cleanup start failed: {type(exc).__name__}: {exc}",
                "orphan_count": len(orphan_list),
            }
        timeout = max(0.05, float(timeout_seconds))
        try:
            process.join(timeout=timeout)
            cleanup_timeout = bool(process.is_alive())
            if cleanup_timeout:
                try:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                            check=False,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=1.0,
                        )
                except Exception:
                    pass
                try:
                    process.terminate()
                except (OSError, ValueError, AttributeError):
                    pass
                try:
                    process.join(timeout=1.0)
                except (OSError, ValueError, AttributeError):
                    pass
                try:
                    if process.is_alive():
                        process.kill()
                        process.join(timeout=1.0)
                except (OSError, ValueError, AttributeError):
                    pass
            return {
                "cleanup_timeout": cleanup_timeout,
                "cleanup_error": "" if not cleanup_timeout else "stage cleanup exceeded deadline",
                "orphan_count": len(orphan_list),
                "cleanup_elapsed_seconds": round(max(0.0, time.monotonic() - started), 6),
            }
        finally:
            try:
                process.close()
            except (OSError, ValueError, AttributeError):
                pass

    close = stop

    def fetch_rows(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise Mt5BrokerError("direct supervisor fetch is disabled; use parent router worker RPC")

    fetch = fetch_rows


__all__ = [
    "BROKER_RESPONSE_SCHEMA_VERSION",
    "BROKER_SCHEMA_VERSION",
    "Mt5BrokerClient",
    "Mt5BrokerConnectionUnavailable",
    "Mt5BrokerError",
    "Mt5BrokerStageError",
    "Mt5BrokerTerminalCallFailed",
    "Mt5BrokerSupervisor",
    "Mt5BrokerTimeout",
]
