"""Durable WAL transaction boundary for the V8 side-path.

The transaction owns every destructive rename used by normal publication and
the BSP/MACD blocked barrier.  A journal is persisted *before* a destination
is moved to backup and updated after each rename, so an interrupted process can
be recovered by the next transaction instance without guessing from clocks.
"""
from __future__ import annotations

import hashlib
import errno
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence


WIN32_SHARING_VIOLATION = 32
# MT5 readers can retain a JSON handle longer than the former 200 ms window.
# Bound sharing-conflict waits to 4.25 s; other errors still fail immediately.
WIN32_RENAME_RETRIES = 20
WIN32_RENAME_RETRY_DELAY_SECONDS = 0.05
WIN32_RENAME_MAX_DELAY_SECONDS = 0.25


def _is_win32_sharing_violation(exc: BaseException) -> bool:
    """Return whether *exc* is the Windows sharing violation we can retry."""

    return getattr(exc, "winerror", None) == WIN32_SHARING_VIOLATION


def _replace_with_win32_retry(
    source: Path | str,
    destination: Path | str,
    *,
    replace_fn: Any | None = None,
) -> None:
    """Retry one rename only for a bounded Windows sharing violation window."""

    operation = os.replace if replace_fn is None else replace_fn
    for attempt in range(WIN32_RENAME_RETRIES):
        try:
            operation(source, destination)
            return
        except OSError as exc:
            if (
                not _is_win32_sharing_violation(exc)
                or attempt + 1 >= WIN32_RENAME_RETRIES
            ):
                raise
            time.sleep(min(
                WIN32_RENAME_RETRY_DELAY_SECONDS * (attempt + 1),
                WIN32_RENAME_MAX_DELAY_SECONDS,
            ))


def _fsync_file(path: Path) -> None:
    """Durably flush one WAL/marker file; fsync failures are fatal."""

    # Windows' CRT rejects fsync on a read-only descriptor (EBADF).  WAL and
    # marker files are ours, so retain a writable descriptor for the flush.
    with Path(path).open("r+b") as handle:
        os.fsync(handle.fileno())


def _fsync_directory(path: Path) -> None:
    """Flush directory metadata, degrading only for known Windows limits."""

    directory = Path(path)
    flags = getattr(os, "O_RDONLY", 0)
    if hasattr(os, "O_DIRECTORY"):
        flags |= int(getattr(os, "O_DIRECTORY"))
    try:
        descriptor = os.open(str(directory), flags)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) in {1, 5, 6, 87}:
            return
        if os.name == "nt" and exc.errno in {
            errno.EACCES,
            errno.EINVAL,
            errno.ENOTSUP,
            errno.EOPNOTSUPP,
        }:
            return
        raise
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            if os.name == "nt" and (
                getattr(exc, "winerror", None) in {1, 5, 6, 87}
                or exc.errno in {errno.EACCES, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}
            ):
                return
            raise
    finally:
        os.close(descriptor)


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    encoded = json.dumps(dict(payload), ensure_ascii=False, indent=2).encode("utf-8")
    for attempt in range(3):
        try:
            with temporary.open("wb") as handle:
                handle.write(encoded)
                handle.flush()
                # A WAL/temp fsync error is fail-closed.  The temporary file
                # remains as evidence and the caller retains its rollback dir.
                os.fsync(handle.fileno())
            break
        except FileNotFoundError:
            if attempt >= 2:
                raise
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            # Preserve an unsynchronised WAL/marker path when possible before
            # propagating the fsync failure.  The caller must not mistake a
            # missing journal for a clean transaction.
            if path.name in {"transaction_journal.json", "recovery_journal.json"} and temporary.exists():
                try:
                    _replace_with_win32_retry(temporary, path)
                except OSError:
                    pass
            raise
    _replace_with_win32_retry(temporary, path)
    _fsync_file(path)
    _fsync_directory(path.parent)


def _read_object(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return dict(value) if isinstance(value, Mapping) else None


def _clock_seq(payload: Mapping[str, Any] | None) -> int | None:
    try:
        payload_map = dict(payload or {})
        clock = payload_map.get("last_clock") or {}
        for key in ("as_of_bar_seq", "as_of_root_l0_idx", "bar_seq", "root_l0_idx"):
            if isinstance(clock, Mapping) and clock.get(key) not in (None, ""):
                return int(clock[key])
        for key in ("as_of_bar_seq", "as_of_root_l0_idx", "bar_seq", "root_l0_idx"):
            if payload_map.get(key) not in (None, ""):
                return int(payload_map[key])
        return None
    except (TypeError, ValueError):
        return None


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


TRANSACTION_GROUP_SCHEMA = "sidepath_transaction_group_v1"


def create_transaction_group(root: Path | str, *, stub: str) -> dict[str, str]:
    """Create an uncommitted cross-volume publication decision descriptor.

    The marker itself is deliberately absent until every member has replaced
    its destinations.  Recovery therefore has one durable decision: absent
    means roll every member back; a valid committed marker means keep every
    member and finish cleanup.
    """

    group_id = uuid.uuid4().hex
    marker_path = Path(root) / f".{stub}.publication_group.{group_id}.json"
    return {
        "schema_version": TRANSACTION_GROUP_SCHEMA,
        "group_id": group_id,
        "marker_path": str(marker_path.resolve()),
    }


def _transaction_group_state(payload: Mapping[str, Any]) -> str:
    group_id = str(payload.get("transaction_group_id") or "").strip()
    marker_text = str(payload.get("transaction_group_marker") or "").strip()
    if not group_id and not marker_text:
        return "unbound"
    if not group_id or not marker_text:
        return "invalid"
    marker_path = Path(marker_text)
    try:
        marker_exists = marker_path.is_file()
    except OSError:
        return "unresolved"
    if not marker_exists:
        return "uncommitted"
    marker = _read_object(marker_path)
    if not marker:
        return "invalid"
    if (
        str(marker.get("schema_version") or "") != TRANSACTION_GROUP_SCHEMA
        or str(marker.get("group_id") or "") != group_id
        or str(marker.get("status") or "") != "committed"
    ):
        return "invalid"
    return "committed"


def commit_transaction_group(group: Mapping[str, Any]) -> Path:
    marker_text = str(group.get("marker_path") or "").strip()
    marker_path = Path(marker_text)
    group_id = str(group.get("group_id") or "").strip()
    if (
        not group_id
        or not marker_text
        or str(group.get("schema_version") or "") != TRANSACTION_GROUP_SCHEMA
    ):
        raise ValueError("transaction group requires marker_path and group_id")
    payload = {
        "schema_version": TRANSACTION_GROUP_SCHEMA,
        "group_id": group_id,
        "status": "committed",
        "committed_at": time.time(),
    }
    _write_json_atomic(marker_path, payload)
    return marker_path


def cleanup_transaction_group(group: Mapping[str, Any]) -> None:
    marker_path = Path(str(group.get("marker_path") or ""))
    if not str(group.get("marker_path") or "").strip():
        return
    try:
        marker_path.unlink()
    except FileNotFoundError:
        return
    _fsync_directory(marker_path.parent)


def _posix_process_creation_token(pid: int) -> str | None:
    stat_path = Path("/proc") / str(pid) / "stat"
    try:
        text = stat_path.read_text(encoding="utf-8")
        closing = text.rfind(")")
        if closing < 0:
            return None
        fields = text[closing + 2 :].split()
        # ``starttime`` is field 22, i.e. offset 19 after state (field 3).
        return fields[19] if len(fields) > 19 else None
    except (OSError, UnicodeError, IndexError):
        return None


def _windows_process_identity(pid: int) -> dict[str, Any]:
    """Probe PID liveness and creation FILETIME without os.kill()."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000
    STILL_ACTIVE = 259
    WAIT_TIMEOUT = 0x00000102
    handle = None
    try:
        kernel32 = __import__("ctypes").WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [__import__("ctypes").c_uint32, __import__("ctypes").c_bool, __import__("ctypes").c_uint32]
        kernel32.OpenProcess.restype = __import__("ctypes").c_void_p
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
            False,
            pid,
        )
        if not handle:
            error = __import__("ctypes").get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER: the positive PID does not exist.
                return {"alive": False, "creation_token": None, "probe": f"open_process:{error}"}
            # Access denied and every other probe failure are ambiguous.  Keep
            # recovery fail-closed instead of rolling back an owner we cannot
            # identify conclusively.
            return {"alive": None, "creation_token": None, "probe": f"open_process:{error}"}

        exit_code = __import__("ctypes").c_uint32()
        if not kernel32.GetExitCodeProcess(handle, __import__("ctypes").byref(exit_code)):
            return {"alive": None, "creation_token": None, "probe": "exit_code_unknown"}
        wait_state = kernel32.WaitForSingleObject(handle, 0)
        alive = bool(wait_state == WAIT_TIMEOUT and exit_code.value == STILL_ACTIVE)

        class _FILETIME(__import__("ctypes").Structure):
            _fields_ = [("dwLowDateTime", __import__("ctypes").c_uint32), ("dwHighDateTime", __import__("ctypes").c_uint32)]

        creation = _FILETIME()
        exit_time = _FILETIME()
        kernel_time = _FILETIME()
        user_time = _FILETIME()
        token: str | None = None
        if kernel32.GetProcessTimes(
            handle,
            __import__("ctypes").byref(creation),
            __import__("ctypes").byref(exit_time),
            __import__("ctypes").byref(kernel_time),
            __import__("ctypes").byref(user_time),
        ):
            token = str((int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime))
        elif alive:
            return {"alive": None, "creation_token": None, "probe": "creation_time_unknown"}
        return {"alive": alive, "creation_token": token, "probe": "windows_api"}
    except (OSError, AttributeError, TypeError):
        return {"alive": None, "creation_token": None, "probe": "windows_api_error"}
    finally:
        if handle:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass


def _process_identity(pid: Any) -> dict[str, Any]:
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return {"pid": None, "alive": False, "creation_token": None, "probe": "invalid_pid"}
    if value <= 0:
        return {"pid": value, "alive": False, "creation_token": None, "probe": "invalid_pid"}
    if os.name == "nt":
        result = _windows_process_identity(value)
        result["pid"] = value
        return result
    if value == os.getpid():
        return {
            "pid": value,
            "alive": True,
            "creation_token": _posix_process_creation_token(value),
            "probe": "self",
        }
    try:
        os.kill(value, 0)
    except PermissionError:
        # The process exists but the current account cannot probe it.  Treat
        # this as unknown/live so recovery fails closed rather than rolling
        # back a writer we cannot identify.
        return {"pid": value, "alive": None, "creation_token": None, "probe": "permission_denied"}
    except (OSError, ProcessLookupError):
        return {"pid": value, "alive": False, "creation_token": None, "probe": "not_found"}
    token = _posix_process_creation_token(value)
    return {
        "pid": value,
        "alive": True,
        "creation_token": token,
        "probe": "posix_proc" if token else "posix_no_creation_token",
    }


def _pid_is_alive(pid: Any) -> bool:
    result = _process_identity(pid)
    # Unknown is deliberately treated as live for rollback decisions.
    return result.get("alive") is not False


def _writer_status(payload: Mapping[str, Any]) -> str:
    identity = payload.get("process_identity")
    pid = payload.get("pid")
    current = _process_identity(pid)
    if current.get("alive") is False:
        return "dead"
    if current.get("alive") is None:
        return "unknown"
    if isinstance(identity, Mapping):
        expected = str(identity.get("creation_token") or "")
        actual = str(current.get("creation_token") or "")
        if expected and actual and expected != actual:
            return "reused"
        if expected and not actual:
            return "unknown"
    return "live"


def _journal_dirs(root: Path, stub: str, label: str | None = None) -> list[Path]:
    """Find current and pre-WAL rollback namespaces for one stub."""

    root = Path(root)
    if label is None:
        patterns = (f".{stub}.*_rollback.*", f".{stub}.*.rollback.*")
    else:
        patterns = (
            f".{stub}.{label}_rollback.*",
            f".{stub}.{label}.rollback.*",
        )
    found: set[Path] = set()
    for pattern in patterns:
        found.update(path for path in root.glob(pattern) if path.is_dir())
    return sorted(found)


def _write_recovery_payload(
    directory: Path,
    payload: Mapping[str, Any],
    *,
    status: str,
    phase: str,
    error: str = "",
) -> dict[str, Any]:
    updated = dict(payload)
    updated["status"] = status
    updated["phase"] = phase
    if error:
        updated["error"] = str(error)
    marker = Path(directory) / "recovery_journal.json"
    journal = Path(directory) / "transaction_journal.json"
    try:
        _write_json_atomic(marker, updated)
    finally:
        # Keep the original WAL self-describing.  If either write fails the
        # caller retains the directory and the surviving artifact as evidence.
        _write_json_atomic(journal, updated)
    return updated


def _is_transaction_evidence(path: Path) -> bool:
    name = Path(path).name
    return name in {"transaction_journal.json", "recovery_journal.json"} or name.startswith(
        (".transaction_journal.json.", ".recovery_journal.json.")
    )


def _cleanup_transaction_directory(directory: Path) -> None:
    """Delete rollback payloads first and durable WAL evidence last.

    A cleanup interruption must never leave old backup material without a
    journal explaining that the visible destinations are already committed or
    recovered.  Directory metadata is flushed between payload and evidence
    removal where the platform supports it.
    """

    directory = Path(directory)
    if not directory.exists():
        return
    children = list(directory.iterdir())
    payloads = [path for path in children if not _is_transaction_evidence(path)]
    evidence = [path for path in children if _is_transaction_evidence(path)]
    for path in payloads:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    _fsync_directory(directory)

    # Temporary journal writes are least authoritative.  Keep the canonical
    # transaction journal until the very last evidence deletion.
    evidence.sort(
        key=lambda path: (
            path.name == "transaction_journal.json",
            path.name == "recovery_journal.json",
            path.name,
        )
    )
    for path in evidence:
        path.unlink(missing_ok=True)
        _fsync_directory(directory)
    directory.rmdir()
    _fsync_directory(directory.parent)


def _recover_transaction_directory(
    directory: Path,
    *,
    force_live: bool = False,
) -> str:
    """Recover one rollback directory without ever guessing a new file."""

    directory = Path(directory)
    marker_path = directory / "recovery_journal.json"
    journal_path = directory / "transaction_journal.json"
    marker = _read_object(marker_path)
    journal = _read_object(journal_path)
    payload = marker or journal
    if not payload:
        # A constructor may have created the rollback namespace and crashed
        # before its first durable WAL write.  Only a genuinely empty
        # directory is safe to discard; any artifact without a journal is
        # unresolved evidence and must fail closed.
        try:
            if any(directory.iterdir()):
                return "unresolved"
            directory.rmdir()
            return "empty_cleaned"
        except OSError:
            return "unresolved"
    status = str(payload.get("status") or "")
    phase = str(payload.get("phase") or "")
    group_state = _transaction_group_state(payload)
    if group_state in {"invalid", "unresolved"}:
        return "unresolved"
    if (
        group_state == "committed"
        or status in {"committed", "recovered"}
        or phase in {"committed", "cleanup_pending", "recovered"}
    ):
        # A published transaction is never rolled back.  Only retry cleanup.
        try:
            _cleanup_transaction_directory(directory)
        except OSError as exc:
            try:
                _write_recovery_payload(
                    directory,
                    payload,
                    status="committed",
                    phase="cleanup_pending",
                    error=str(exc),
                )
            except OSError:
                pass
            return "cleanup_pending"
        return "committed_cleaned"
    if marker is None and not force_live and status == "active":
        writer_status = _writer_status(payload)
        if writer_status in {"live", "unknown"}:
            return "skipped_live"

    failures: list[str] = []
    entries = payload.get("entries") or []
    for raw in reversed(entries if isinstance(entries, list) else []):
        if not isinstance(raw, Mapping):
            continue
        destination = Path(str(raw.get("destination") or ""))
        backup = Path(str(raw.get("backup") or ""))
        existed = bool(raw.get("existed"))
        backup_created = bool(raw.get("backup_created")) or backup.exists()
        replaced = bool(raw.get("destination_replaced")) or str(raw.get("phase") or "") in {
            "replacing",
            "replaced",
        }
        try:
            if backup_created and backup.exists():
                _replace_with_win32_retry(backup, destination)
            elif not existed and replaced and destination.exists():
                intended = str(raw.get("intended_digest") or "")
                actual = _sha256_file(destination)
                if not intended or actual != intended:
                    raise OSError(
                        f"new destination digest mismatch; refusing delete: {destination}"
                    )
                destination.unlink()
        except OSError as exc:
            failures.append(f"{destination}: {exc}")
    if failures:
        try:
            _write_recovery_payload(
                directory,
                payload,
                status="incomplete",
                phase="recovery_failed",
                error="; ".join(failures),
            )
        except OSError:
            pass
        return "recovery_failed"
    try:
        recovered = _write_recovery_payload(
            directory,
            payload,
            status="recovered",
            phase="recovered",
        )
        _cleanup_transaction_directory(directory)
    except OSError as exc:
        try:
            _write_recovery_payload(
                directory,
                locals().get("recovered", payload),
                status="recovered",
                phase="cleanup_pending",
                error=str(exc),
            )
        except OSError:
            pass
        return "cleanup_pending"
    return "recovered_cleaned"


def recover_incomplete_sidepath_transactions(
    root: Path | str,
    *,
    stub: str,
    labels: Sequence[str] | None = None,
    force_live: bool = False,
) -> dict[str, int]:
    """Explicitly recover all orphaned labels for one stub before reading state.

    Normal transaction construction only scans its own label.  This API is
    the cross-label boundary used by production orchestration while holding
    the per-stub process lock.
    """

    wanted = {str(label) for label in labels} if labels else None
    summary = {
        "scanned": 0,
        "recovered": 0,
        "committed_cleaned": 0,
        "cleanup_pending": 0,
        "empty_cleaned": 0,
        "recovery_failed": 0,
        "skipped_live": 0,
        "unresolved": 0,
        "active": 0,
    }
    for directory in _journal_dirs(Path(root), str(stub)):
        if wanted is not None and not any(
            f".{stub}.{label}_rollback." in directory.name
            or f".{stub}.{label}.rollback." in directory.name
            for label in wanted
        ):
            continue
        summary["scanned"] += 1
        result = _recover_transaction_directory(directory, force_live=force_live)
        if result == "recovered_cleaned":
            summary["recovered"] += 1
        elif result == "committed_cleaned":
            summary["committed_cleaned"] += 1
        elif result == "cleanup_pending":
            summary["cleanup_pending"] += 1
        elif result == "empty_cleaned":
            summary["empty_cleaned"] += 1
        elif result == "recovery_failed":
            summary["recovery_failed"] += 1
        elif result == "skipped_live":
            summary["skipped_live"] += 1
            summary["active"] += 1
        elif result in {"ignored", "unknown", "unresolved"}:
            summary["unresolved"] += 1
    return summary


def assert_recovery_summary_clean(summary: Mapping[str, Any] | None) -> dict[str, Any]:
    """Fail closed before any state/cache read when WAL recovery is uncertain."""

    normalized = dict(summary or {})
    fatal = {
        key: int(normalized.get(key) or 0)
        for key in ("recovery_failed", "skipped_live", "unresolved", "active")
        if int(normalized.get(key) or 0) > 0
    }
    if fatal:
        raise RuntimeError(f"sidepath recovery unresolved before state read: {fatal}")
    return normalized


class SidepathPublicationTransaction:
    """Same-volume staged transaction with a durable write-ahead journal."""

    def __init__(self, root: Path | str, *, stub: str, label: str = "production") -> None:
        self.root = Path(root)
        self.stub = str(stub)
        self.label = str(label)
        self.root.mkdir(parents=True, exist_ok=True)
        self._recover_incomplete_journals()
        token = f"{os.getpid()}.{uuid.uuid4().hex[:8]}"
        self.stage_dir = self.root / f".{self.stub}.{self.label}_stage.{token}"
        self.rollback_dir = self.root / f".{self.stub}.{self.label}_rollback.{token}"
        self._journal_path = self.rollback_dir / "transaction_journal.json"
        self._recovery_marker = self.rollback_dir / "recovery_journal.json"
        self._entries: list[dict[str, Any]] = []
        self.receipt: dict[str, Any] | None = None
        self._committed = False
        self._closed = False
        self._recovery_required = False
        self._cleanup_pending = False
        self._transaction_group: dict[str, str] | None = None
        self._created_at = time.time()
        self._process_identity = _process_identity(os.getpid())
        self.stage_dir.mkdir(parents=True, exist_ok=True)

    @property
    def recovery_required(self) -> bool:
        return bool(self._recovery_required)

    @property
    def closed(self) -> bool:
        return bool(self._closed)

    @property
    def committed(self) -> bool:
        """Destinations are installed; finalization or WAL recovery must finish."""
        return bool(self._committed)

    @property
    def entries(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(entry) for entry in self._entries)

    def _journal_payload(
        self,
        *,
        status: str = "active",
        phase: str | None = None,
        error: str = "",
    ) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        for entry in self._entries:
            row = dict(entry)
            for key in ("source", "destination", "backup"):
                if isinstance(row.get(key), Path):
                    row[key] = str(row[key])
            entries.append(row)
        effective_phase = (
            phase
            if phase is not None
            else (str(entries[-1].get("phase") or "prepared") if entries else "prepared")
        )
        payload: dict[str, Any] = {
            "schema_version": "sidepath_transaction_wal_v1",
            "status": status,
            "phase": effective_phase,
            "stub": self.stub,
            "transaction_label": self.label,
            "pid": os.getpid(),
            "process_identity": dict(self._process_identity),
            "created_at": self._created_at,
            "entries": entries,
        }
        if self._transaction_group is not None:
            payload["transaction_group_id"] = self._transaction_group["group_id"]
            payload["transaction_group_marker"] = self._transaction_group["marker_path"]
        if error:
            payload["error"] = str(error)
        return payload

    def bind_transaction_group(self, group: Mapping[str, Any]) -> None:
        if self._entries or self._committed:
            raise RuntimeError("transaction group must be bound before commit")
        group_id = str(group.get("group_id") or "").strip()
        marker_path = str(group.get("marker_path") or "").strip()
        if not group_id or not marker_path:
            raise ValueError("transaction group requires marker_path and group_id")
        self._transaction_group = {
            "group_id": group_id,
            "marker_path": str(Path(marker_path).resolve()),
        }

    def _persist_journal(
        self,
        *,
        status: str = "active",
        phase: str | None = None,
        error: str = "",
    ) -> None:
        _write_json_atomic(
            self._journal_path,
            self._journal_payload(status=status, phase=phase, error=error),
        )

    def _persist_recovery_marker(
        self,
        *,
        error: str = "",
        status: str = "incomplete",
        phase: str | None = None,
    ) -> None:
        _write_json_atomic(
            self._recovery_marker,
            self._journal_payload(status=status, phase=phase, error=error),
        )

    def _recover_incomplete_journals(self) -> dict[str, int]:
        """Recover only this label; production uses the explicit cross-label API."""
        summary = recover_incomplete_sidepath_transactions(
            self.root,
            stub=self.stub,
            labels=(self.label,),
        )
        # A transaction constructor must not proceed over unresolved recovery
        # evidence.  Cross-label production callers use the guarded explicit
        # API before constructing any label transaction.
        return assert_recovery_summary_clean(summary)

    def stage_json(self, destination: Path | str, payload: Mapping[str, Any]) -> Path:
        destination = Path(destination)
        staged = self.stage_dir / destination.name
        _write_json_atomic(staged, payload)
        return staged

    def stage_state(self, destination: Path | str, payload: Mapping[str, Any]) -> Path:
        return self.stage_json(destination, payload)

    def stage_observer_state(
        self,
        *,
        online_state_path: Path | str,
        online_state: Mapping[str, Any],
        macd_state_path: Path | str | None = None,
        macd_state: Mapping[str, Any] | None = None,
        prewatch_state_path: Path | str | None = None,
        prewatch_state: Mapping[str, Any] | None = None,
    ) -> tuple[Path, ...]:
        staged = [self.stage_state(online_state_path, online_state)]
        if macd_state_path is not None and macd_state is not None:
            staged.append(self.stage_state(macd_state_path, macd_state))
        if prewatch_state_path is not None and prewatch_state is not None:
            staged.append(self.stage_state(prewatch_state_path, prewatch_state))
        return tuple(staged)

    def stage_file(self, source: Path | str, destination: Path | str) -> Path:
        source, destination = Path(source), Path(destination)
        staged = self.stage_dir / destination.name
        shutil.copyfile(source, staged)
        return staged

    def _record_failure(self, error: BaseException) -> None:
        self._recovery_required = True
        try:
            self._persist_journal(status="failed", phase="recovery_pending", error=str(error))
            self._persist_recovery_marker(
                error=str(error), phase="recovery_pending"
            )
        except OSError:
            # Preserve the original rename error; the rollback directory and
            # any successfully registered backup remain operator-visible.
            pass

    def commit(
        self,
        pairs: Sequence[tuple[Path | str, Path | str]],
        *,
        replace_staged_file: Any | None = None,
    ) -> None:
        if self._closed:
            raise RuntimeError("sidepath transaction is closed")
        if self._recovery_required:
            raise RuntimeError(
                "sidepath transaction requires recovery; refusing further renames"
            )
        try:
            for index, (source_raw, destination_raw) in enumerate(pairs):
                source, destination = Path(source_raw), Path(destination_raw)
                if not source.is_file():
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                backup = self.rollback_dir / f"{index:04d}_{destination.name}"
                intended_digest = _sha256_file(source)
                entry: dict[str, Any] = {
                    "index": index,
                    "source": source,
                    "destination": destination,
                    "backup": backup,
                    "existed": destination.exists(),
                    "backup_created": False,
                    "destination_replaced": False,
                    "intended_digest": intended_digest,
                    "intended_size": source.stat().st_size,
                    "phase": "prepared",
                }
                self._entries.append(entry)
                self._persist_journal(phase="prepared")
                if entry["existed"]:
                    _replace_with_win32_retry(destination, backup)
                    entry["backup_created"] = True
                    entry["phase"] = "backup_created"
                    self._persist_journal(phase="backup_created")
                else:
                    entry["backup_created"] = False
                    entry["phase"] = "backup_absent"
                    self._persist_journal(phase="backup_absent")
                entry["phase"] = "replacing"
                self._persist_journal(phase="replacing")
                _replace_with_win32_retry(
                    source,
                    destination,
                    replace_fn=replace_staged_file,
                )
                entry["destination_replaced"] = True
                entry["phase"] = "replaced"
                self._persist_journal(phase="replaced")
            self._committed = True
        except BaseException as exc:
            self._record_failure(exc)
            # Restore every entry that was already replaced, but retain the
            # failed WAL/marker until the caller explicitly aborts or a fresh
            # instance performs recovery.  This preserves evidence while
            # keeping the visible destination set atomic for current callers.
            try:
                self._restore_entries()
            except OSError as restore_exc:
                self._record_failure(restore_exc)
            raise

    def commit_state(
        self,
        pairs: Sequence[tuple[Path | str, Path | str]],
        *,
        generation: str = "",
        market_input_revision: str = "",
    ) -> dict[str, Any]:
        self.commit(pairs)
        entries: list[dict[str, Any]] = []
        for _, destination_raw in pairs:
            destination = Path(destination_raw)
            if destination.is_file():
                digest = hashlib.sha256(destination.read_bytes()).hexdigest()
                entries.append(
                    {
                        "name": destination.name,
                        "path": str(destination),
                        "sha256": f"sha256:{digest}",
                        "size": destination.stat().st_size,
                    }
                )
        receipt: dict[str, Any] = {
            "schema_version": "sidepath_state_receipt_v1",
            "transaction_label": self.label,
            "stub": self.stub,
            "generation": str(generation),
            "market_input_revision": str(market_input_revision),
            "entries": entries,
        }
        receipt["self_revision"] = _sha256_json(receipt)
        self.receipt = receipt
        return receipt

    def cache_proof(self, destinations: Sequence[Path | str] | None = None) -> dict[str, Any]:
        paths = [Path(path) for path in (destinations or ())]
        if not paths and self.receipt:
            paths = [Path(entry["path"]) for entry in self.receipt.get("entries") or ()]
        files: list[dict[str, Any]] = []
        for path in paths:
            if not path.is_file():
                return {"valid": False, "reason": f"missing:{path}"}
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            files.append({"name": path.name, "sha256": f"sha256:{digest}", "size": path.stat().st_size})
        return {"valid": True, "files": files}

    def verify_cache_proof(self, proof: Mapping[str, Any] | None = None) -> bool:
        candidate = proof or self.receipt or {}
        entries = candidate.get("entries") if isinstance(candidate, Mapping) else None
        if not isinstance(entries, Sequence):
            return False
        for entry in entries:
            if not isinstance(entry, Mapping):
                return False
            path = Path(str(entry.get("path") or ""))
            if not path.is_file():
                return False
            expected = str(entry.get("sha256") or "")
            if expected != "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest():
                return False
        return True

    def _restore_entries(self) -> None:
        if self._closed:
            return
        failures: list[str] = []
        for entry in reversed(self._entries):
            destination = Path(entry["destination"])
            backup = Path(entry["backup"])
            try:
                if (bool(entry.get("backup_created")) or backup.exists()) and backup.exists():
                    _replace_with_win32_retry(backup, destination)
                elif not bool(entry.get("existed")) and destination.exists():
                    intended = str(entry.get("intended_digest") or "")
                    phase = str(entry.get("phase") or "")
                    replaced = bool(entry.get("destination_replaced")) or phase in {
                        "replacing",
                        "replaced",
                    }
                    if replaced:
                        if intended and _sha256_file(destination) != intended:
                            raise OSError(
                                f"new destination digest mismatch; refusing delete: {destination}"
                            )
                        if not intended and not bool(entry.get("destination_replaced")):
                            raise OSError(
                                f"missing intended digest; refusing delete: {destination}"
                            )
                        destination.unlink()
            except OSError as exc:
                failures.append(f"{destination}: {exc}")
        if failures:
            raise OSError("sidepath rollback failed; recovery evidence retained: " + "; ".join(failures))

    def abort(self) -> None:
        if self._closed:
            return
        if self._transaction_group is not None:
            state = _transaction_group_state(
                {
                    "transaction_group_id": self._transaction_group["group_id"],
                    "transaction_group_marker": self._transaction_group["marker_path"],
                }
            )
            if state == "committed":
                raise RuntimeError(
                    "cannot roll back transaction after group commit decision"
                )
        try:
            self._restore_entries()
        except OSError as exc:
            self._record_failure(exc)
            raise
        self._entries.clear()
        self._committed = False
        self._recovery_required = False
        try:
            self._remove_journals()
        except OSError as exc:
            self._record_failure(exc)
            raise
        self.close()

    def _remove_journals(self) -> None:
        failures: list[str] = []
        for path in (self._journal_path, self._recovery_marker):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        if failures:
            raise OSError("sidepath journal cleanup failed: " + "; ".join(failures))

    def _persist_cleanup_pending(self, error: BaseException) -> None:
        self._cleanup_pending = True
        try:
            self._persist_journal(
                status="committed",
                phase="cleanup_pending",
                error=str(error),
            )
            self._persist_recovery_marker(
                status="committed",
                phase="cleanup_pending",
                error=str(error),
            )
        except OSError:
            # A surviving committed journal is still sufficient to prevent a
            # later process from rolling back a published destination.
            pass

    def finalize(self) -> None:
        if self._closed:
            return
        if self._recovery_required:
            raise RuntimeError("cannot finalize a transaction requiring recovery")
        if self._transaction_group is not None:
            state = _transaction_group_state(
                {
                    "transaction_group_id": self._transaction_group["group_id"],
                    "transaction_group_marker": self._transaction_group["marker_path"],
                }
            )
            if state != "committed":
                raise RuntimeError(
                    "cannot finalize transaction before group commit decision"
                )
        # Completion itself is a WAL phase.  If this fsync fails, do not
        # remove any journal or rollback evidence and let the error propagate.
        self._persist_journal(status="committed", phase="committed")
        self._persist_recovery_marker(status="committed", phase="committed")
        try:
            if self.stage_dir.exists():
                shutil.rmtree(self.stage_dir)
            _cleanup_transaction_directory(self.rollback_dir)
        except OSError as exc:
            self._persist_cleanup_pending(exc)
            raise
        self._entries.clear()
        self._committed = False
        self._closed = True

    def close(self) -> None:
        if self._closed or self._recovery_required:
            return
        if self._committed:
            self.finalize()
            return
        shutil.rmtree(self.stage_dir, ignore_errors=True)
        shutil.rmtree(self.rollback_dir, ignore_errors=True)
        self._closed = True

    def __enter__(self) -> "SidepathPublicationTransaction":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            self.abort()
        elif self._committed:
            self.finalize()
        else:
            self.close()

    def commit_blocked_barrier(
        self,
        *,
        online_state: Mapping[str, Any],
        online_state_path: Path | str,
        macd_state: Mapping[str, Any] | None = None,
        macd_state_path: Path | str | None = None,
        prewatch_state: Mapping[str, Any] | None = None,
        prewatch_state_path: Path | str | None = None,
        supplemental_proof_path: Path | str | None = None,
        supplemental_proof_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Commit canonical BSP/MACD blocked state, idempotent by full digest."""
        online_path = Path(online_state_path)
        incoming_seq = _clock_seq(online_state)
        current = _read_object(online_path)
        current_seq = _clock_seq(current)
        if incoming_seq is not None and current_seq is not None and incoming_seq < current_seq:
            raise ValueError("blocked barrier cannot move backwards")
        expected_states: list[tuple[Path, Mapping[str, Any]]] = [(online_path, online_state)]
        if macd_state_path is not None and macd_state is not None:
            expected_states.append((Path(macd_state_path), macd_state))
        if prewatch_state_path is not None and prewatch_state is not None:
            expected_states.append((Path(prewatch_state_path), prewatch_state))
        if incoming_seq is not None and current_seq == incoming_seq:
            complete = True
            for path, expected in expected_states:
                actual = _read_object(path)
                if (
                    actual is None
                    or not bool(actual.get("pending_blocked_gap_recovery"))
                    or _clock_seq(actual) != incoming_seq
                    or _sha256_json(actual) != _sha256_json(dict(expected))
                ):
                    complete = False
                    break
            if complete and supplemental_proof_path is None:
                self.close()
                return {
                    "status": "blocked_barrier_noop",
                    "online_state_path": str(online_path),
                    "as_of_bar_seq": incoming_seq,
                }

        pairs: list[tuple[Path, Path]] = []
        for path, state in expected_states:
            pairs.append((self.stage_json(path, state), path))
        if supplemental_proof_path is not None:
            if supplemental_proof_context is None:
                raise ValueError("blocked barrier supplemental proof context is required")
            proof = dict(supplemental_proof_context)
            proof["schema_version"] = "pending_blocked_observer_proof_v1"
            proof["required_observer_files"] = [
                {"scope": "state", "name": destination.name, "sha256": _sha256_file(staged),
                 "size": staged.stat().st_size, "mtime_ns": staged.stat().st_mtime_ns,
                 "generation": str(proof.get("generation") or "")}
                for staged, destination in pairs
            ]
            proof["self_revision"] = _sha256_json(proof)
            proof_path = Path(supplemental_proof_path)
            pairs.append((self.stage_json(proof_path, proof), proof_path))
        self.commit(pairs)
        self.finalize()
        return {
            "status": "blocked_barrier_committed",
            "online_state_path": str(online_path),
            "macd_state_path": str(macd_state_path) if macd_state_path else "",
            "prewatch_state_path": str(prewatch_state_path) if prewatch_state_path else "",
            "as_of_bar_seq": incoming_seq,
        }


__all__ = [
    "SidepathPublicationTransaction",
    "assert_recovery_summary_clean",
    "cleanup_transaction_group",
    "commit_transaction_group",
    "create_transaction_group",
    "recover_incomplete_sidepath_transactions",
]
