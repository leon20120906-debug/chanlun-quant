"""Storage policy for A-share diagnostics. Never runs in quote retrieval."""
from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import stat
from contextlib import contextmanager
from ctypes import wintypes as w
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from a_share_scanner.production_runtime import (
    PROCESS_IDENTITY_VERIFIED_DEAD, atomic_write_json, process_identity_state,
)

_RETENTION_DAYS = 7
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_INTRADAY = Path("var/output/a_share_current_l0/intraday")
_LOG = logging.getLogger(__name__)
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
_RUN_FILES = {"request.json", "creation.json", "run_receipt.json", "diagnostics",
              "second_watch.html", "second_watch.json"}


@contextmanager
def _exclusive(path: Path, *, directory=False):
    """Reject redirects and use the very same Windows handle for check and change."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = w.HANDLE
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    # GENERIC_READ + GENERIC_WRITE for the directory, GENERIC_READ + DELETE for a file.
    access = 0xC0000000 if directory else 0x80010000
    flags = 0x00200000 | (0x02000000 if directory else 0)  # open reparse point / backup semantics
    raw = kernel.CreateFileW(str(path), access, 0, None, 3, flags, None)
    if raw == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = w.HANDLE(raw)
    try:
        buf = ctypes.create_unicode_buffer(32768)
        length = kernel.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
        if not 0 < length < len(buf) or Path(buf.value.removeprefix("\\\\?\\")) != path:
            raise OSError("unexpected diagnostic path")
        yield kernel, handle
    finally:
        kernel.CloseHandle(handle)


def _compress_directory(folder: Path) -> None:
    # Only newly created TDX children inherit compression. No traversal of old output.
    folder.mkdir(parents=True, exist_ok=True)
    if folder.resolve(strict=True) != folder or folder.lstat().st_file_attributes & _REPARSE:
        return
    if folder.stat().st_file_attributes & stat.FILE_ATTRIBUTE_COMPRESSED:
        return
    with _exclusive(folder, directory=True) as (kernel, handle):
        mode, returned = w.WORD(1), w.DWORD()
        if not kernel.DeviceIoControl(handle, 0x9C040, ctypes.byref(mode), 2,
                                      None, 0, ctypes.byref(returned), None):
            raise ctypes.WinError(ctypes.get_last_error())


def prepare_diagnostics(run_dir: Path, *, manual=False) -> None:
    root = run_dir / "diagnostics"
    if manual:
        if os.environ.get("A_SHARE_DIAGNOSTICS_ROOT", "").strip():
            return  # An explicit caller-owned destination is outside this policy.
    else:
        os.environ["A_SHARE_DIAGNOSTICS_ROOT"] = str(root)
    if os.name == "nt":
        try:
            if root.resolve() == root:
                _compress_directory(root / "tdx_rejected")
        except Exception as exc:
            # Compression is optional. The original atomic writer still has to succeed.
            _LOG.warning("TDX compression unavailable (%s)", type(exc).__name__)


def _regular(st):
    return (stat.S_ISREG(st.st_mode) and st.st_nlink == 1
            and not st.st_file_attributes & (_REPARSE | stat.FILE_ATTRIBUTE_READONLY
                                              | stat.FILE_ATTRIBUTE_ENCRYPTED | stat.FILE_ATTRIBUTE_OFFLINE))


def _closed_run(run: Path) -> str | None:
    if any(p.name not in _RUN_FILES or p.lstat().st_file_attributes & _REPARSE for p in run.iterdir()):
        return None
    evidence = {}
    for name in _RUN_FILES - {"diagnostics"}:
        path = run / name
        if name.startswith("second_watch") and not path.exists():
            continue
        if not _regular(path.lstat()):
            return None
        raw = path.read_bytes()
        if b"tdx_rejected" in raw:
            return None
        evidence[name] = raw
    request = json.loads(evidence["request.json"])
    receipt = json.loads(evidence["run_receipt.json"])
    creation = json.loads(evidence["creation.json"])
    worker = receipt["worker"]
    if (request["purpose"] != "intraday" or request["trade_date"] != run.name
            or not re.fullmatch(run.name + "-[a-f0-9]{32}", request["run_id"])
            or receipt["status"] != "COMPLETE" or receipt["last_closed"] != run.name + " 15:00:00"
            or any(receipt[k] != request[k] for k in ("run_id", "trade_date", "bundle_id"))
            # Earlier frozen workers omitted stock_revision from both records.
            or ("stock_revision" in request) != ("stock_revision" in receipt)
            or request.get("stock_revision") != receipt.get("stock_revision")
            or creation["run_id"] != request["run_id"]
            or creation["request_sha256"] != hashlib.sha256(evidence["request.json"]).hexdigest()
            or creation["identity"]["identity_verified"] is not True
            or any(creation["identity"][k] != worker[k] for k in ("pid", "process_start_marker"))
            or process_identity_state(worker["pid"], expected_identity=worker) != PROCESS_IDENTITY_VERIFIED_DEAD):
        return None
    return request["run_id"]


def _matches(raw: bytes, symbol: str, day: str, cutoff: float) -> bool:
    payload = json.loads(raw)
    failure = payload["failure_context"]
    observed = datetime.fromisoformat(payload["observed_at"])
    if (payload["schema_version"] != "tdx_rejected_5m_end_response_v1"
            or payload["response_format"] != "pytdx_decoded_pages"
            or payload["symbol"] != symbol.replace("_", ".")
            or observed.date().isoformat() != day or observed.tzinfo is not None
            or observed.replace(tzinfo=_SHANGHAI).timestamp() > cutoff
            or failure["code"] != "invalid_5m_session" or not failure["invalid_time"].endswith("T13:00:00")
            or not payload["normalized_rows"]):
        return False
    rows = [r for page in payload["raw_pages"] for r in page["rows"]]
    data = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return bool(rows) and hashlib.sha256(data).hexdigest() == payload["raw_sha256"]


def _remove_response(path: Path, cutoff: float) -> int:
    import msvcrt

    if not re.fullmatch(r"[0-9]{6}_[0-9]{6}_[a-f0-9]{32}\.json", path.name):
        return 0
    st = path.lstat()
    if not _regular(st) or st.st_mtime > cutoff or not 0 < st.st_size <= 16 * 1024**2:
        return 0
    with _exclusive(path) as (kernel, handle):
        # The CRT owns only the duplicate. Keep the exclusive original for disposition.
        duplicate = w.HANDLE()
        current = w.HANDLE(-1)
        if not kernel.DuplicateHandle(current, handle, current, ctypes.byref(duplicate), 0, False, 2):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(duplicate.value, os.O_RDONLY | os.O_BINARY)
        except Exception:
            kernel.CloseHandle(duplicate)
            raise
        with os.fdopen(fd, "rb") as stream:
            actual = os.fstat(fd)
            if (not _regular(actual) or not os.path.samestat(actual, st)
                    or actual.st_mtime_ns != st.st_mtime_ns or actual.st_size != st.st_size
                    or not _matches(stream.read(), path.parent.name, path.parent.parent.name, cutoff)):
                return 0
        delete = w.BOOL(True)
        if not kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)):
            raise ctypes.WinError(ctypes.get_last_error())
    return st.st_size


def _expire_day(run: Path, cutoff: float, now: datetime) -> None:
    root = run / "diagnostics"
    folder = root / "tdx_rejected" / run.name
    if not folder.is_dir() or folder.resolve(strict=True) != folder:
        return
    if (any(p.name not in {"tdx_rejected", "tdx_retention.json"} for p in root.iterdir())
            or any(p.name != run.name for p in folder.parent.iterdir())):
        return
    summary = root / "tdx_retention.json"
    previous = None
    if os.path.lexists(summary):
        if not _regular(summary.lstat()):
            return
        previous = json.loads(summary.read_bytes())
        if previous.get("status") != "partial":
            return
    run_id = _closed_run(run)
    if not run_id:
        return
    record = dict(run_id=run_id, trade_date=run.name, retention_days=_RETENTION_DAYS,
                  reason="invalid_5m_session_1300", removed=0, removed_bytes=0)
    if previous is not None:
        if previous.get("run_id") != run_id or previous.get("trade_date") != run.name:
            return
        record.update(removed=int(previous["removed"]), removed_bytes=int(previous["removed_bytes"]))
    # No deletion if we cannot first commit the audit record. An interrupted sweep
    # keeps its in-progress marker for review instead of reporting a false count.
    record.update(status="started", checked_at=now.isoformat(), retained=0)
    atomic_write_json(summary, record)
    for symbol in folder.iterdir():
        if (not re.fullmatch(r"(sh|sz)_[0-9]{6}", symbol.name) or not symbol.is_dir()
                or symbol.lstat().st_file_attributes & _REPARSE):
            record["retained"] += 1
            continue
        before = record["removed"]
        for path in symbol.iterdir():
            try:
                size = _remove_response(path, cutoff)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                size = 0
            if size:
                record["removed"] += 1
                record["removed_bytes"] += size
            else:
                record["retained"] += 1
        if record["removed"] > before:
            try:
                if not any(symbol.iterdir()) and symbol.resolve(strict=True) == symbol:
                    symbol.rmdir()
            except OSError:
                pass  # A nonempty or held directory is safe to leave in place.
    record["status"] = "partial" if record["retained"] else "complete"
    atomic_write_json(summary, record)


def expire_intraday(root: Path, now: datetime) -> None:
    """Called under the monitor lock after the session and its receipt have finished."""
    if os.name != "nt":
        return
    try:
        base = root / _INTRADAY
        if base.resolve(strict=True) != base:
            return
        cutoff = now.replace(tzinfo=_SHANGHAI) - timedelta(days=_RETENTION_DAYS)
        for run in base.iterdir():
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", run.name) or run.name > str(cutoff.date()):
                continue
            try:
                _expire_day(run, cutoff.timestamp(), now)
            except Exception as exc:
                _LOG.warning("TDX retention skipped %s (%s)", run.name, type(exc).__name__)
    except Exception as exc:
        _LOG.warning("TDX retention unavailable (%s)", type(exc).__name__)
