from __future__ import annotations

"""Restart-safe primitives for the supervised A-share production run.

The module deliberately contains no market-data logic.  It is a small,
fail-closed runtime layer used by the Windows Task Scheduler entry point and
unit tests.  All state writes are atomic and all timestamps are ISO-8601 with
an explicit Asia/Shanghai timezone where possible.
"""

import hashlib
import inspect
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

try:  # pragma: no cover - import availability is platform dependent
    import msvcrt  # type: ignore
except ImportError:  # pragma: no cover
    msvcrt = None  # type: ignore
try:  # pragma: no cover - Windows does not expose fcntl
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore


SHANGHAI = ZoneInfo("Asia/Shanghai")
MANIFEST_SCHEMA_VERSION = "a_share_production_run_manifest_v3"
_LOCAL_HELD_LOCKS: set[str] = set()


class RuntimeErrorBase(RuntimeError):
    """Base class for runtime failures that must fail closed."""


class CalendarDataError(RuntimeErrorBase):
    pass


class LockHeldError(RuntimeErrorBase):
    def __init__(self, message: str, *, path: str | Path | None = None, owner: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.path = str(path or "")
        self.owner = dict(owner or {})

    def to_dict(self) -> dict[str, Any]:
        return {"error": type(self).__name__, "message": str(self), "path": self.path, "owner": dict(self.owner)}


class ManifestTransitionError(RuntimeErrorBase):
    pass


class ArtifactValidationError(RuntimeErrorBase):
    pass


class WindowsJobObjectError(RuntimeErrorBase):
    """The supervisor could not attach a child to a kill-on-close job."""


class ProcessTerminationUnconfirmed(RuntimeErrorBase):
    """A kill request completed without identity-confirmed process death."""


class _WindowsJobObject:
    """Minimal ctypes Job Object wrapper.

    The handle is intentionally kept in the parent process.  Windows closes
    it if the parent crashes; ``KILL_ON_JOB_CLOSE`` then terminates the child
    and every Rust/network descendant instead of leaving a second scanner.
    """

    def __init__(self, process: Any | None = None) -> None:
        self.handle: Any = None
        self._kernel32: Any = None
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise WindowsJobObjectError("CreateJobObjectW failed")

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job,
            9,  # JobObjectExtendedLimitInformation
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            kernel32.CloseHandle(job)
            raise WindowsJobObjectError("SetInformationJobObject failed")
        self.handle = job
        self._kernel32 = kernel32
        if process is not None:
            process_handle = getattr(process, "_handle", None)
            if not process_handle or not kernel32.AssignProcessToJobObject(job, process_handle):
                kernel32.CloseHandle(job)
                self.handle = None
                raise WindowsJobObjectError("AssignProcessToJobObject failed")

    def resume(self, process: Any) -> None:
        """Resume a process created suspended after it is assigned to this job.

        Windows process creation is intentionally split into create-suspended,
        assign-to-job, and resume.  That closes the small race in which a
        child could spawn descendants before the kill-on-close job was in
        place.  On non-Windows this wrapper is a no-op.
        """
        if os.name != "nt" or self.handle is None or self._kernel32 is None:
            return
        import ctypes
        from ctypes import wintypes

        thread_handle = getattr(process, "_thread", None)
        if thread_handle:
            self._kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
            self._kernel32.ResumeThread.restype = wintypes.DWORD
            result = self._kernel32.ResumeThread(thread_handle)
            if int(result) == 0xFFFFFFFF:
                raise WindowsJobObjectError(
                    f"ResumeThread failed: {ctypes.get_last_error()}"
                )
            return
        # CPython closes the primary thread handle immediately after
        # ``CreateProcess``.  ``NtResumeProcess`` is the supported kernel
        # fallback for that API shape and resumes the suspended process only
        # after the Job Object assignment above has succeeded.
        process_handle = getattr(process, "_handle", None)
        if not process_handle:
            raise WindowsJobObjectError("suspended child process handle is unavailable")
        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        resume_process = ntdll.NtResumeProcess
        resume_process.argtypes = [wintypes.HANDLE]
        resume_process.restype = ctypes.c_long
        status = resume_process(process_handle)
        if int(status) != 0:
            raise WindowsJobObjectError(f"NtResumeProcess failed: 0x{int(status) & 0xFFFFFFFF:08x}")

    def close(self) -> None:
        if self.handle is not None and self._kernel32 is not None:
            self._kernel32.CloseHandle(self.handle)
        self.handle = None


class _WindowsAtomicProcess:
    """Small ``Popen``-compatible wrapper for a CreateProcessW child."""

    def __init__(self, process_handle: Any, thread_handle: Any, pid: int, *, kernel32: Any) -> None:
        import subprocess as _subprocess

        self._handle = _subprocess.Handle(process_handle)
        self._thread = _subprocess.Handle(thread_handle)
        self.pid = int(pid)
        self.returncode: int | None = None
        self._kernel32 = kernel32

    def poll(self) -> int | None:
        import ctypes
        from ctypes import wintypes

        code = wintypes.DWORD()
        if not self._kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
            raise WindowsJobObjectError(f"GetExitCodeProcess failed: {ctypes.get_last_error()}")
        if int(code.value) == 259:  # STILL_ACTIVE
            return None
        self.returncode = ctypes.c_long(code.value).value if code.value >= 0x80000000 else int(code.value)
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        import ctypes

        milliseconds = 0xFFFFFFFF if timeout is None else max(0, int(float(timeout) * 1000))
        result = self._kernel32.WaitForSingleObject(self._handle, milliseconds)
        if int(result) == 0x102:  # WAIT_TIMEOUT
            raise subprocess.TimeoutExpired(cmd=None, timeout=timeout)
        if int(result) not in {0x0, 0x80}:  # WAIT_OBJECT_0 / abandoned
            raise WindowsJobObjectError(f"WaitForSingleObject failed: {ctypes.get_last_error()}")
        code = self.poll()
        return int(code if code is not None else -1)

    def terminate(self) -> None:
        self.kill()

    def kill(self) -> None:
        import ctypes

        if not self._kernel32.TerminateProcess(self._handle, 1):
            error = ctypes.get_last_error()
            # ERROR_ACCESS_DENIED/ERROR_INVALID_PARAMETER commonly means the
            # process already exited; identity polling remains authoritative.
            if error not in {5, 87}:
                raise ProcessTerminationUnconfirmed(f"TerminateProcess failed: {error}")


def _create_process_w_in_job(argv: Sequence[str], kwargs: Mapping[str, Any], job: _WindowsJobObject) -> _WindowsAtomicProcess:
    """Create a suspended child with ``PROC_THREAD_ATTRIBUTE_JOB_LIST``.

    The job is attached by the kernel as part of ``CreateProcessW`` itself;
    there is no post-``Popen`` association window.  The primary thread is then
    resumed only after the process/job handles have been fully materialised.
    """
    if os.name != "nt" or job.handle is None:
        raise WindowsJobObjectError("atomic Windows process creation requires a job handle")
    import ctypes
    from ctypes import wintypes

    kernel32 = job._kernel32
    PROCESS_CREATION_FLAGS = 0x00000004 | 0x00000400  # CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT
    PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
    EXTENDED_STARTUPINFO_PRESENT = 0x00080000

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    si = STARTUPINFOEXW()
    si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
    si.StartupInfo.dwFlags = 0
    inheritable: list[int] = []
    for field_name, std_name in (("hStdOutput", "stdout"), ("hStdError", "stderr"), ("hStdInput", "stdin")):
        stream = kwargs.get(std_name)
        if stream is None:
            continue
        try:
            handle_value = int(stream.fileno())
            handle_value = int(msvcrt.get_osfhandle(handle_value)) if msvcrt is not None else handle_value
        except (AttributeError, OSError, ValueError) as exc:
            raise WindowsJobObjectError(f"invalid child std handle: {std_name}") from exc
        try:
            os.set_handle_inheritable(handle_value, True)
        except OSError as exc:
            raise WindowsJobObjectError(f"child std handle is not inheritable: {std_name}") from exc
        setattr(si.StartupInfo, field_name, wintypes.HANDLE(handle_value))
        inheritable.append(handle_value)
    if inheritable:
        si.StartupInfo.dwFlags |= 0x00000100  # STARTF_USESTDHANDLES

    required = ctypes.c_size_t(0)
    kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(required))
    if required.value <= 0:
        raise WindowsJobObjectError(f"InitializeProcThreadAttributeList sizing failed: {ctypes.get_last_error()}")
    attribute_buffer = ctypes.create_string_buffer(required.value)
    si.lpAttributeList = ctypes.cast(attribute_buffer, ctypes.c_void_p)
    if not kernel32.InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, ctypes.byref(required)):
        raise WindowsJobObjectError(f"InitializeProcThreadAttributeList failed: {ctypes.get_last_error()}")
    try:
        job_value = wintypes.HANDLE(job.handle)
        if not kernel32.UpdateProcThreadAttribute(
            si.lpAttributeList,
            0,
            PROC_THREAD_ATTRIBUTE_JOB_LIST,
            ctypes.byref(job_value),
            ctypes.sizeof(job_value),
            None,
            None,
        ):
            raise WindowsJobObjectError(f"UpdateProcThreadAttribute(JOB_LIST) failed: {ctypes.get_last_error()}")
        command = subprocess.list2cmdline([os.fsdecode(item) for item in argv])
        command_buffer = ctypes.create_unicode_buffer(command)
        env = kwargs.get("env")
        env_buffer = None
        env_ptr = None
        if env is not None:
            env_buffer = ctypes.create_unicode_buffer(
                "".join(f"{key}={value}\0" for key, value in sorted(dict(env).items())) + "\0"
            )
            env_ptr = ctypes.cast(env_buffer, ctypes.c_void_p)
        cwd = os.fsdecode(kwargs.get("cwd")) if kwargs.get("cwd") is not None else None
        pi = PROCESS_INFORMATION()
        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID, wintypes.LPVOID,
            wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
            ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        if not kernel32.CreateProcessW(
            None,
            command_buffer,
            None,
            None,
            bool(inheritable),
            PROCESS_CREATION_FLAGS | EXTENDED_STARTUPINFO_PRESENT,
            env_ptr,
            cwd,
            ctypes.byref(si),
            ctypes.byref(pi),
        ):
            raise WindowsJobObjectError(f"CreateProcessW failed: {ctypes.get_last_error()}")
        process = _WindowsAtomicProcess(pi.hProcess, pi.hThread, int(pi.dwProcessId), kernel32=kernel32)
        kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
        kernel32.ResumeThread.restype = wintypes.DWORD
        if int(kernel32.ResumeThread(pi.hThread)) == 0xFFFFFFFF:
            process.kill()
            raise WindowsJobObjectError(f"ResumeThread failed: {ctypes.get_last_error()}")
        return process
    finally:
        try:
            kernel32.DeleteProcThreadAttributeList(si.lpAttributeList)
        except Exception:
            pass


def now_shanghai() -> datetime:
    return datetime.now(tz=SHANGHAI)


def iso_now(value: datetime | None = None) -> str:
    current = value or now_shanghai()
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    return current.astimezone(SHANGHAI).isoformat(timespec="seconds")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class TradingCalendar:
    """Read-only, explicit trading-day whitelist.

    Unknown dates are never guessed.  The JSON may contain a ``days`` mapping
    or a list of records (``date``/``status``); both are normalized to the
    same fail-closed interface.
    """

    VALID_STATUSES = {"OPEN", "CLOSED", "UNKNOWN"}

    def __init__(
        self,
        path: str | Path,
        *,
        expected_timezone: str = "Asia/Shanghai",
        verify_digest: bool = True,
    ) -> None:
        self.path = Path(path)
        self.expected_timezone = expected_timezone
        self.payload = self._load(verify_digest=verify_digest)
        self.timezone = str(self.payload.get("timezone") or "")
        if self.timezone != expected_timezone:
            raise CalendarDataError(
                f"calendar timezone must be {expected_timezone!r}, got {self.timezone!r}"
            )
        self.days = self._normalize_days(self.payload.get("days"))

    def _load(self, *, verify_digest: bool) -> dict[str, Any]:
        if not self.path.is_file():
            raise CalendarDataError(f"trading calendar missing: {self.path}")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CalendarDataError(f"invalid trading calendar: {self.path}") from exc
        if not isinstance(raw, dict):
            raise CalendarDataError("trading calendar must be a JSON object")
        if str(raw.get("schema_version") or "") not in {
            "a_share_trading_calendar_v1",
            "a_share_trading_calendar_v2",
        }:
            raise CalendarDataError("unsupported trading calendar schema")
        if verify_digest:
            expected = str(raw.get("digest_sha256") or "").lower()
            if not expected or expected != self.compute_digest(raw):
                raise CalendarDataError("trading calendar digest mismatch")
        return dict(raw)

    @classmethod
    def compute_digest(cls, payload: Mapping[str, Any]) -> str:
        # The digest covers metadata as well as the whitelist.  Excluding only
        # the digest fields prevents an operator from changing the official
        # source/issuer annotation without invalidating the file.
        basis = {
            key: value
            for key, value in dict(payload).items()
            if key not in {"digest_sha256", "digest_algorithm"}
        }
        days = basis.get("days")
        if isinstance(days, Mapping):
            basis["days"] = {
                str(key): str(value).upper()
                for key, value in sorted(days.items(), key=lambda item: str(item[0]))
            }
        elif isinstance(days, list):
            basis["days"] = sorted(
                [
                    {
                        "date": str(item.get("date") or ""),
                        "status": str(item.get("status") or "UNKNOWN").upper(),
                    }
                    for item in days
                    if isinstance(item, Mapping)
                ],
                key=lambda item: item["date"],
            )
        return sha256_bytes(_canonical_json(basis))

    @classmethod
    def from_default(cls, root: str | Path | None = None) -> "TradingCalendar":
        base = Path(root) if root else Path(__file__).resolve().parents[2]
        return cls(base / "config" / "a_share_trading_calendar_2026.json")

    @classmethod
    def _normalize_days(cls, raw: Any) -> dict[str, str]:
        if isinstance(raw, Mapping):
            items = raw.items()
        elif isinstance(raw, list):
            items = (
                (item.get("date"), item.get("status"))
                for item in raw
                if isinstance(item, Mapping)
            )
        else:
            raise CalendarDataError("trading calendar days must be a mapping/list")
        result: dict[str, str] = {}
        for key, value in items:
            text = str(key or "")
            try:
                date.fromisoformat(text)
            except ValueError as exc:
                raise CalendarDataError(f"invalid calendar date: {text}") from exc
            status = str(value or "UNKNOWN").upper()
            if status not in cls.VALID_STATUSES:
                raise CalendarDataError(f"invalid calendar status: {status}")
            result[text] = status
        return result

    def status(self, value: date | datetime | str) -> str:
        if isinstance(value, datetime):
            if value.tzinfo is not None:
                value = value.astimezone(SHANGHAI)
            key = value.date().isoformat()
        elif isinstance(value, date):
            key = value.isoformat()
        else:
            try:
                key = date.fromisoformat(str(value)).isoformat()
            except ValueError:
                return "UNKNOWN"
        return self.days.get(key, "UNKNOWN")

    def is_open(self, value: date | datetime | str) -> bool:
        return self.status(value) == "OPEN"

    def require_open(self, value: date | datetime | str) -> None:
        status = self.status(value)
        if status != "OPEN":
            raise CalendarDataError(f"trading day is not OPEN: {value} ({status})")

    def current_status(self, *, now: datetime | None = None) -> str:
        current = now or now_shanghai()
        return self.status(current.astimezone(SHANGHAI).date())


def _valid_captured_identity(identity: Mapping[str, Any] | None, *, pid: int) -> bool:
    """Return whether ``identity`` is safe to use as a death-proof anchor."""
    if not isinstance(identity, Mapping):
        return False
    try:
        captured_pid = int(identity.get("pid"))
    except (TypeError, ValueError):
        return False
    return bool(
        captured_pid > 0
        and int(pid) > 0
        and captured_pid == int(pid)
        and identity.get("identity_verified") is True
        and str(identity.get("process_start_marker") or "").strip()
    )


def _query_process_identity(
    pid: int,
    *,
    expected_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Call ``process_identity`` while tolerating legacy test doubles.

    Production uses the keyword argument so Windows can distinguish a fresh
    ``ERROR_INVALID_PARAMETER`` query from a previously captured identity.  A
    number of focused tests replace the function with a one-argument callable;
    signature inspection keeps those doubles deterministic without swallowing
    real ``TypeError`` exceptions raised by the implementation.
    """
    if expected_identity is None:
        return process_identity(pid)
    try:
        parameters = inspect.signature(process_identity).parameters
    except (TypeError, ValueError):
        parameters = {}
    if "expected_identity" in parameters or any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    ):
        return process_identity(pid, expected_identity=expected_identity)
    return process_identity(pid)


def process_identity(
    pid: int | None = None,
    *,
    expected_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture a process identity with fail-closed Windows liveness semantics.

    ``OpenProcess`` returning ``NULL`` is not by itself proof of death: query
    access can be denied and the PID may be malformed/reused.  Windows only
    gives us a verified-dead result for a positive PID when the immediately
    captured ``GetLastError`` is ``ERROR_INVALID_PARAMETER`` (87).  The caller
    still has to compare that result with a previously persisted, verified
    identity marker before clearing a termination block.
    """
    value = int(pid if pid is not None else os.getpid())
    # ``identity_verified`` distinguishes a real liveness/creation-time query
    # from a fail-closed fallback.  A missing marker is never sufficient to
    # clear a persisted termination block across process restarts.
    identity: dict[str, Any] = {"pid": value, "identity_verified": False}
    marker: str | None = None
    if os.name == "nt":
        # An explicit PID must be positive.  In particular, do not let the
        # Windows ERROR_INVALID_PARAMETER path below turn pid 0/negative into
        # a verified-dead identity.
        if pid is not None and value <= 0:
            identity["alive"] = None
            identity["query_error"] = "invalid_pid"
            identity["process_start_marker"] = ""
            return identity
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            handle = kernel32.OpenProcess(0x1000, False, value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                identity["alive"] = True
                exit_code = wintypes.DWORD()
                kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                kernel32.GetExitCodeProcess.restype = wintypes.BOOL
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) and int(exit_code.value) != 259:
                    identity["alive"] = False
                creation = wintypes.FILETIME()
                exit_time = wintypes.FILETIME()
                kernel_time = wintypes.FILETIME()
                user_time = wintypes.FILETIME()
                kernel32.GetProcessTimes.argtypes = [
                    wintypes.HANDLE,
                    ctypes.POINTER(wintypes.FILETIME),
                    ctypes.POINTER(wintypes.FILETIME),
                    ctypes.POINTER(wintypes.FILETIME),
                    ctypes.POINTER(wintypes.FILETIME),
                ]
                kernel32.GetProcessTimes.restype = wintypes.BOOL
                if kernel32.GetProcessTimes(
                    handle,
                    ctypes.byref(creation),
                    ctypes.byref(exit_time),
                    ctypes.byref(kernel_time),
                    ctypes.byref(user_time),
                ):
                    marker = str(
                        (int(creation.dwHighDateTime) << 32)
                        | int(creation.dwLowDateTime)
                    )
                    identity["identity_verified"] = True
                kernel32.CloseHandle(handle)
            else:
                # ``GetLastError`` must be read immediately after the failed
                # OpenProcess call.  Any later ctypes call can overwrite it.
                error_code = int(ctypes.get_last_error())
                identity["open_process_error"] = error_code
                if (
                    value > 0
                    and error_code == 87  # ERROR_INVALID_PARAMETER
                    and _valid_captured_identity(expected_identity, pid=value)
                ):
                    # No process can be opened for this positive PID.  This is
                    # a verified liveness result, but the persisted expected
                    # identity still has to be checked by the caller.
                    identity["alive"] = False
                    identity["identity_verified"] = True
                else:
                    # ERROR_ACCESS_DENIED and every other error are
                    # inconclusive; never turn them into a death proof.
                    identity["alive"] = None
        except Exception:
            identity["alive"] = None
            identity["identity_verified"] = False
    else:
        # Linux exposes a monotonic process-start value in /proc.  Fall back
        # to kill(pid, 0) on POSIX systems without /proc (macOS/BSD).
        try:
            stat = Path(f"/proc/{value}/stat").read_text(encoding="ascii")
            marker = stat.rsplit(")", 1)[-1].split()[19]
            identity["alive"] = True
            identity["identity_verified"] = True
        except (OSError, IndexError):
            try:
                identity["alive"] = os.kill(value, 0) is None
                # ``kill(pid, 0)`` proves existence on platforms without
                # ``/proc`` but does not provide a creation marker.  Keep the
                # query marked unverified so it cannot resolve an old child.
                identity["identity_verified"] = False
            except ProcessLookupError:
                identity["alive"] = False
                identity["identity_verified"] = True
            except OSError:
                identity["alive"] = False
                identity["identity_verified"] = False
    # A monotonic identity is not persisted across reboot, but it prevents
    # treating a missing PID as an active owner while the lock is held.
    identity["process_start_marker"] = marker or str(value)
    return identity


PROCESS_IDENTITY_ALIVE = "alive"
PROCESS_IDENTITY_VERIFIED_DEAD = "verified_dead"
PROCESS_IDENTITY_UNKNOWN = "unknown"


def _classify_process_identity(
    actual: Mapping[str, Any] | None,
    *,
    expected_identity: Mapping[str, Any] | None = None,
) -> str:
    """Classify an identity query without collapsing unknown into dead.

    ``alive=False`` is only a death proof when the query itself is verified.
    On Windows an ``ERROR_INVALID_PARAMETER`` query is verified only when it
    is compared against a previously captured identity.  A missing marker, an
    unverified query, or a live PID whose marker differs from the expected
    child is deliberately ``unknown``; callers must block rather than treating
    a potentially reused PID as safely gone.
    """
    if not isinstance(actual, Mapping) or actual.get("identity_verified") is not True:
        return PROCESS_IDENTITY_UNKNOWN
    try:
        actual_pid = int(actual.get("pid"))
    except (TypeError, ValueError):
        return PROCESS_IDENTITY_UNKNOWN
    if actual_pid <= 0:
        return PROCESS_IDENTITY_UNKNOWN
    if expected_identity is not None:
        if expected_identity.get("identity_verified") is not True:
            return PROCESS_IDENTITY_UNKNOWN
        try:
            expected_pid = int(expected_identity.get("pid"))
        except (TypeError, ValueError):
            return PROCESS_IDENTITY_UNKNOWN
        if expected_pid <= 0:
            return PROCESS_IDENTITY_UNKNOWN
        if actual_pid != expected_pid:
            return PROCESS_IDENTITY_UNKNOWN
        expected_marker = str(expected_identity.get("process_start_marker") or "").strip()
        actual_marker = str(actual.get("process_start_marker") or "").strip()
        if not expected_marker or not actual_marker:
            return PROCESS_IDENTITY_UNKNOWN
        # A missing process cannot be compared to a marker.  If a live PID is
        # present, however, a differing marker is definitive PID reuse.
        if actual.get("alive") is True and actual_marker != expected_marker:
            return PROCESS_IDENTITY_UNKNOWN
    if actual.get("alive") is True:
        return PROCESS_IDENTITY_ALIVE
    if actual.get("alive") is False:
        # On Windows ERROR_INVALID_PARAMETER only proves that a PID is gone
        # when it is compared with a previously captured identity.  Without
        # that anchor, a bare PID query remains UNKNOWN (fail closed).
        if (
            os.name == "nt"
            and actual.get("open_process_error") == 87
            and expected_identity is None
        ):
            return PROCESS_IDENTITY_UNKNOWN
        return PROCESS_IDENTITY_VERIFIED_DEAD
    return PROCESS_IDENTITY_UNKNOWN


def process_identity_state(
    pid: int | None,
    *,
    expected_identity: Mapping[str, Any] | None = None,
) -> str:
    """Return the tri-state identity result for ``pid``.

    The public state is one of ``alive``, ``verified_dead``, or ``unknown``.
    Query errors and malformed PIDs are intentionally represented by
    ``unknown`` so timeout/recovery code can persist a
    ``TERMINATION_UNCONFIRMED`` block instead of guessing.
    """
    if pid in (None, ""):
        return PROCESS_IDENTITY_UNKNOWN
    try:
        actual = _query_process_identity(int(pid), expected_identity=expected_identity)
    except Exception:
        return PROCESS_IDENTITY_UNKNOWN
    return _classify_process_identity(actual, expected_identity=expected_identity)


def process_is_alive(pid: int | None, *, expected_identity: Mapping[str, Any] | None = None) -> bool:
    """Compatibility boolean; use :func:`process_identity_state` for proof."""
    return process_identity_state(pid, expected_identity=expected_identity) == PROCESS_IDENTITY_ALIVE


class RunLock(AbstractContextManager["RunLock"]):
    """A process lock whose ownership is released by OS handle close."""

    def __init__(self, path: str | Path, *, blocking: bool = False) -> None:
        self.path = Path(path)
        self.blocking = bool(blocking)
        self._handle: Any = None
        self.acquired = False
        self._lock_key = str(self.path.resolve())

    def acquire(self) -> "RunLock":
        if self.acquired:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # ``msvcrt.locking`` permits a second lock from the same process on
        # some Windows CRT versions.  Keep an in-process guard as well so a
        # duplicate scheduler invocation in this interpreter is deterministic.
        if self._lock_key in _LOCAL_HELD_LOCKS:
            raise LockHeldError(
                f"run lock is already held: {self.path}",
                path=self.path,
                owner={
                    "pid": os.getpid(),
                    "identity": process_identity(os.getpid()),
                    "alive": True,
                    "scope": "same_process",
                },
            )
        handle: Any = None
        try:
            # ``msvcrt.locking`` locks bytes relative to the current file
            # pointer.  Opening with ``a+b`` leaves that pointer at EOF, so
            # two processes could each lock a different byte after metadata
            # had already grown.  Materialise exactly one sentinel byte and
            # reopen as ``r+b``; all lock attempts are then anchored at byte 0.
            try:
                self.path.open("xb").close()
            except FileExistsError:
                pass
            handle = self.path.open("r+b")
            handle.seek(0)
            first = handle.read(1)
            if first == b"":
                handle.seek(0)
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if msvcrt is not None:
                mode = msvcrt.LK_LOCK if self.blocking else msvcrt.LK_NBLCK
                msvcrt.locking(handle.fileno(), mode, 1)
            elif fcntl is not None:
                flags = fcntl.LOCK_EX
                if not self.blocking:
                    flags |= fcntl.LOCK_NB
                fcntl.flock(handle.fileno(), flags)
            else:  # pragma: no cover - highly unusual Python platform
                raise RuntimeErrorBase("no platform file-lock implementation")
        except (OSError, IOError) as exc:
            owner: dict[str, Any] = {}
            try:
                raw_owner = self.path.read_text(encoding="utf-8")
                decoded = json.loads(raw_owner) if raw_owner.strip() else {}
                if isinstance(decoded, Mapping):
                    owner = dict(decoded)
                    if owner.get("pid") not in (None, ""):
                        owner["alive"] = process_is_alive(int(owner["pid"]))
            except (OSError, ValueError, json.JSONDecodeError):
                pass
            try:
                handle.close()
            except (AttributeError, OSError):
                pass
            raise LockHeldError(f"run lock is already held: {self.path}", path=self.path, owner=owner) from exc
        self._handle = handle
        self.acquired = True
        _LOCAL_HELD_LOCKS.add(self._lock_key)
        try:
            handle.seek(0)
            handle.truncate(0)
            handle.write(_canonical_json({"pid": os.getpid(), "identity": process_identity(os.getpid()), "acquired_at": iso_now()}) + b"\n")
            handle.flush()
        except OSError:
            # Lock ownership remains valid even when metadata cannot be
            # written; callers still have the OS-enforced lock.
            pass
        return self

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            self.acquired = False
            _LOCAL_HELD_LOCKS.discard(self._lock_key)
            return
        try:
            if msvcrt is not None:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            elif fcntl is not None:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            handle.close()
            self.acquired = False
            _LOCAL_HELD_LOCKS.discard(self._lock_key)

    def __enter__(self) -> "RunLock":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


_ALLOWED_TRANSITIONS = {
    "NEW": {"STARTED", "SKIPPED", "FAILED_PREFLIGHT", "ABANDONED"},
    "STARTED": {"HEARTBEAT", "REPORT_PUBLISHED", "SUCCEEDED", "FAILED", "FAILED_PREFLIGHT", "ABANDONED", "UNCERTAIN", "TERMINATION_UNCONFIRMED"},
    "HEARTBEAT": {"HEARTBEAT", "REPORT_PUBLISHED", "SUCCEEDED", "FAILED", "FAILED_PREFLIGHT", "ABANDONED", "UNCERTAIN", "TERMINATION_UNCONFIRMED"},
    "REPORT_PUBLISHED": {"COMPLETING", "FAILED", "ABANDONED", "TERMINATION_UNCONFIRMED"},
    "COMPLETING": {"SUCCEEDED", "DELIVERY_UNCERTAIN", "FAILED", "ABANDONED", "TERMINATION_UNCONFIRMED"},
    "UNCERTAIN": {"COMPLETING", "SUCCEEDED", "FAILED", "ABANDONED", "TERMINATION_UNCONFIRMED"},
    "SUCCEEDED": set(),
    "FAILED": set(),
    "ABANDONED": set(),
    "SKIPPED": set(),
    "DELIVERY_UNCERTAIN": set(),
    "FAILED_PREFLIGHT": set(),
    "TERMINATION_UNCONFIRMED": set(),
}
_TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "FAILED_PREFLIGHT", "ABANDONED", "SKIPPED", "DELIVERY_UNCERTAIN", "TERMINATION_UNCONFIRMED"}


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    data = json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True)
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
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


class RunManifestStore:
    """Atomic v3 run manifest with explicit terminal transitions."""

    def __init__(self, path: str | Path, *, run_id: str | None = None) -> None:
        self.path = Path(path)
        self.run_id = str(run_id or self.path.parent.name)

    def read(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            return None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ManifestTransitionError(f"invalid run manifest: {self.path}") from exc
        if not isinstance(payload, dict):
            raise ManifestTransitionError("run manifest must be an object")
        return dict(payload)

    def write(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(payload)
        existing = self.read()
        if existing and str(existing.get("status") or "").upper() in _TERMINAL_STATUSES:
            # Terminal manifests are append-only snapshots.  Rewriting a
            # terminal status with different evidence would break replay and
            # auditability, so callers must create a new run instead.
            if any(data.get(key) != existing.get(key) for key in set(data) | set(existing)):
                raise ManifestTransitionError("terminal run manifest is immutable")
            return existing
        data.setdefault("schema_version", MANIFEST_SCHEMA_VERSION)
        data.setdefault("run_id", self.run_id)
        data.setdefault("updated_at", iso_now())
        _atomic_write_json(self.path, data)
        return data

    def transition(self, status: str, **fields: Any) -> dict[str, Any]:
        target = str(status or "").upper()
        if target not in _ALLOWED_TRANSITIONS:
            raise ManifestTransitionError(f"unknown manifest status: {target}")
        current = self.read()
        current_status = str((current or {}).get("status") or "NEW").upper()
        if current_status in _TERMINAL_STATUSES and target == current_status:
            # Replaying the same terminal transition is idempotent, but it
            # may not add or alter evidence.  Return the frozen snapshot
            # without refreshing ``updated_at``.
            if current is not None and any(current.get(key) != value for key, value in fields.items()):
                raise ManifestTransitionError("terminal run manifest is immutable")
            return dict(current or {})
        if target != current_status and target not in _ALLOWED_TRANSITIONS.get(current_status, set()):
            raise ManifestTransitionError(f"invalid transition {current_status} -> {target}")
        data = dict(current or {})
        data.update(fields)
        data["status"] = target
        data["updated_at"] = iso_now()
        if target == "STARTED":
            data.setdefault("started_at", data["updated_at"])
            data.setdefault("started_monotonic", time.monotonic())
        if target in {"SUCCEEDED", "FAILED", "FAILED_PREFLIGHT", "ABANDONED", "SKIPPED", "DELIVERY_UNCERTAIN", "TERMINATION_UNCONFIRMED"}:
            data.setdefault("finished_at", data["updated_at"])
            data.setdefault("finished_monotonic", time.monotonic())
        if target == "TERMINATION_UNCONFIRMED":
            # Resolution is intentionally absent until a later locked audit
            # proves the original child identity dead.
            data.setdefault("resolution", None)
        return self.write(data)

    # Small compatibility aliases keep the state store easy to exercise from
    # maintenance scripts without exposing a second implementation.
    load = read
    save = write
    set_status = transition

    def start(self, **fields: Any) -> dict[str, Any]:
        fields.setdefault("owner_pid", os.getpid())
        fields.setdefault("owner_identity", process_identity(os.getpid()))
        return self.transition("STARTED", **fields)

    def heartbeat(self, **fields: Any) -> dict[str, Any]:
        return self.transition("HEARTBEAT", **fields)

    def finalize(self, *, ok: bool, status: str | None = None, **fields: Any) -> dict[str, Any]:
        chosen = str(status or ("SUCCEEDED" if ok else "FAILED")).upper()
        if chosen not in {"SUCCEEDED", "FAILED", "FAILED_PREFLIGHT", "ABANDONED", "SKIPPED", "UNCERTAIN", "DELIVERY_UNCERTAIN", "TERMINATION_UNCONFIRMED"}:
            raise ManifestTransitionError(f"invalid final status: {chosen}")
        return self.transition(chosen, ok=bool(ok), **fields)

    def resolve_termination_unconfirmed(
        self,
        *,
        resolved_at: str | None = None,
        reason: str = "verified_dead",
        verified_dead: bool = True,
    ) -> dict[str, Any]:
        """Atomically record an operator-visible termination resolution.

        ``TERMINATION_UNCONFIRMED`` is intentionally terminal and otherwise
        immutable.  Resolution is the one narrowly-scoped append-only update
        allowed for that state.  The record is explicit (timestamp, reason,
        and verification flag) and callers cannot clear a block without
        ``verified_dead=True``.
        """
        current = self.read()
        if current is None:
            raise ManifestTransitionError("cannot resolve a missing run manifest")
        if str(current.get("status") or "").upper() != "TERMINATION_UNCONFIRMED":
            raise ManifestTransitionError("only TERMINATION_UNCONFIRMED manifests can be resolved")
        existing = current.get("resolution")
        if isinstance(existing, Mapping):
            if (
                existing.get("verified_dead") is True
                and str(existing.get("resolved_at") or "").strip()
                and str(existing.get("reason") or "").strip()
            ):
                return current
        if not bool(verified_dead):
            raise ManifestTransitionError("termination resolution requires verified_dead=True")
        reason_text = str(reason or "").strip()
        if not reason_text:
            raise ManifestTransitionError("termination resolution reason is required")
        stamp = str(resolved_at or iso_now())
        if not stamp.strip():
            raise ManifestTransitionError("termination resolution resolved_at is required")
        data = dict(current)
        data["resolution"] = {
            "resolved_at": stamp,
            "reason": reason_text,
            "verified_dead": True,
        }
        data["updated_at"] = iso_now()
        _atomic_write_json(self.path, data)
        return self.read() or data

    def mark_abandoned(self, *, reason: str = "process_crash", **fields: Any) -> dict[str, Any]:
        current = self.read()
        if current is None:
            return self.write({"status": "ABANDONED", "ok": False, "reason": reason, **fields})
        if str(current.get("status") or "").upper() in _TERMINAL_STATUSES:
            return current
        return self.transition("ABANDONED", reason=reason, ok=False, **fields)

    @classmethod
    def resolve_unconfirmed_terminations(
        cls,
        root: str | Path,
    ) -> list[dict[str, Any]]:
        """Audit every unresolved termination block below ``root``.

        This scan deliberately covers all dates/runs, not only the requested
        trading date.  A block is cleared only when both persisted owner and
        child identities are present and fresh identity queries prove both
        processes dead; missing identity, PID reuse, liveness, or an
        inconclusive query stays blocking.  Successful resolution is written
        atomically before the result is returned.
        """

        directory = Path(root)
        outcomes: list[dict[str, Any]] = []
        if not directory.is_dir():
            return outcomes

        def _resolution_is_valid(value: Any) -> bool:
            return (
                isinstance(value, Mapping)
                and bool(value.get("verified_dead") is True)
                and bool(str(value.get("resolved_at") or "").strip())
                and bool(str(value.get("reason") or "").strip())
            )

        def _verify_identity(
            payload: Mapping[str, Any],
            *,
            role: str,
        ) -> tuple[str, str]:
            """Verify one persisted process identity without guessing.

            The owner and child are deliberately audited independently.  A
            dead child is not enough to clear a blocker while its recorded
            owner is still alive, has an unknown identity, or has no
            verifiable identity at all.
            """
            identity_key = f"{role}_identity"
            pid_key = f"{role}_pid"
            raw_identity = payload.get(identity_key)
            if not isinstance(raw_identity, Mapping):
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_missing"
            expected = dict(raw_identity)
            expected_marker = str(expected.get("process_start_marker") or "").strip()
            if not expected_marker or expected.get("identity_verified") is not True:
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_unverifiable"
            raw_pid = payload.get(pid_key)
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError):
                return PROCESS_IDENTITY_UNKNOWN, f"{pid_key}_missing"
            if pid <= 0:
                return PROCESS_IDENTITY_UNKNOWN, f"{pid_key}_invalid"
            try:
                captured_pid = int(expected.get("pid"))
            except (TypeError, ValueError):
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_pid_missing"
            if captured_pid <= 0 or captured_pid != pid:
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_pid_invalid"
            try:
                actual = _query_process_identity(pid, expected_identity=expected)
            except Exception:
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_query_failed"
            if not isinstance(actual, Mapping) or "alive" not in actual:
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_query_failed"
            if actual.get("identity_verified") is not True:
                return PROCESS_IDENTITY_UNKNOWN, f"{identity_key}_query_unverified"
            state = _classify_process_identity(actual, expected_identity=expected)
            if state == PROCESS_IDENTITY_ALIVE:
                return state, f"{role}_still_alive"
            if state == PROCESS_IDENTITY_UNKNOWN and actual.get("alive") is True:
                actual_marker = str(actual.get("process_start_marker") or "").strip()
                if actual_marker and actual_marker != expected_marker:
                    return state, f"{role}_pid_reused"
                return state, f"{role}_still_alive"
            if state == PROCESS_IDENTITY_VERIFIED_DEAD:
                # Only an identity-verified query reporting no live process
                # can clear a durable termination block.  A false/unverified
                # value is handled above and remains unresolved.
                return state, "verified_dead"
            return state, f"{identity_key}_query_inconclusive"

        for path in sorted(directory.glob("**/manifest.json")):
            store = cls(path)
            try:
                payload = store.read()
            except ManifestTransitionError:
                continue
            if not payload:
                continue
            status = str(payload.get("status") or "").upper()
            # A supervisor may persist a non-blocking preflight summary when
            # one or more *other* manifests remain termination blockers.  It
            # intentionally has no child identity of its own, so treating it
            # as a fresh TERMINATION_UNCONFIRMED source would create a
            # permanent childless blocker.  Only this explicit schema is
            # skipped; ordinary childless TERMINATION_UNCONFIRMED manifests
            # remain auditable and therefore fail closed.
            if status == "FAILED_PREFLIGHT" and payload.get("termination_summary_record") is True:
                continue
            if status != "TERMINATION_UNCONFIRMED":
                continue
            if _resolution_is_valid(payload.get("resolution")):
                continue
            owner_state, owner_reason = _verify_identity(payload, role="owner")
            child_state, child_reason = _verify_identity(payload, role="child")
            owner_verified_dead = owner_state == PROCESS_IDENTITY_VERIFIED_DEAD
            child_verified_dead = child_state == PROCESS_IDENTITY_VERIFIED_DEAD
            verified_dead = owner_verified_dead and child_verified_dead
            if verified_dead:
                reason = "verified_dead"
                try:
                    resolved = store.resolve_termination_unconfirmed(
                        resolved_at=iso_now(),
                        reason=reason,
                        verified_dead=True,
                    )
                except Exception as exc:
                    outcomes.append(
                        {
                            "path": str(path),
                            "run_id": str(payload.get("run_id") or path.parent.name),
                            "resolved": False,
                            "verified_dead": False,
                            "reason": "resolution_write_failed",
                            "owner_identity_state": owner_state,
                            "child_identity_state": child_state,
                            "owner_verified_dead": owner_verified_dead,
                            "child_verified_dead": child_verified_dead,
                            "error_type": type(exc).__name__,
                        }
                    )
                    continue
                outcomes.append(
                    {
                        "path": str(path),
                        "run_id": str(resolved.get("run_id") or path.parent.name),
                        "resolved": True,
                        "verified_dead": True,
                        "reason": reason,
                        "owner_identity_state": owner_state,
                        "child_identity_state": child_state,
                        "owner_verified_dead": owner_verified_dead,
                        "child_verified_dead": child_verified_dead,
                        "resolution": dict(resolved.get("resolution") or {}),
                    }
                )
            else:
                # Report the owner first: even a verified-dead child cannot
                # clear the blocker while owner identity proof is absent or
                # says that the owner is still alive.
                reason = owner_reason if not owner_verified_dead else child_reason
                outcomes.append(
                    {
                        "path": str(path),
                        "run_id": str(payload.get("run_id") or path.parent.name),
                        "resolved": False,
                        "verified_dead": False,
                        "reason": reason,
                        "owner_identity_state": owner_state,
                        "child_identity_state": child_state,
                        "owner_verified_dead": owner_verified_dead,
                        "child_verified_dead": child_verified_dead,
                    }
                )
        return outcomes

    # Explicit alias for callers/tests that want to emphasize that this is an
    # audit performed at lock acquisition rather than a one-off recovery.
    audit_termination_unconfirmed = resolve_unconfirmed_terminations

    @classmethod
    def recover_abandoned(
        cls,
        root: str | Path,
        *,
        stale_after_seconds: int = 4 * 60 * 60,
        now: datetime | None = None,
        immediate_dead_owner: bool = True,
    ) -> list[dict[str, Any]]:
        directory = Path(root)
        recovered: list[dict[str, Any]] = []
        cutoff = (now or now_shanghai()).timestamp() - max(0, int(stale_after_seconds))
        if not directory.is_dir():
            return recovered
        for path in sorted(directory.glob("**/manifest.json")):
            store = cls(path)
            payload = store.read()
            if not payload or str(payload.get("status") or "").upper() not in {"STARTED", "HEARTBEAT", "UNCERTAIN", "REPORT_PUBLISHED", "COMPLETING"}:
                continue
            stamp = payload.get("updated_at") or payload.get("heartbeat_at") or payload.get("started_at")
            try:
                parsed = datetime.fromisoformat(str(stamp))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=SHANGHAI)
                stale = parsed.timestamp() < cutoff
            except (TypeError, ValueError):
                stale = True
            owner_dead = False
            owner_identity_state = PROCESS_IDENTITY_UNKNOWN
            owner_pid: int | None = None
            if payload.get("owner_pid") not in (None, ""):
                try:
                    owner_pid = int(payload.get("owner_pid"))
                except (TypeError, ValueError):
                    owner_pid = None
            # Staleness is only a reason to perform an identity check.  It is
            # never proof that the owner exited: an owner that is still alive
            # must remain a blocker rather than being marked ABANDONED.
            owner_check_required = bool(immediate_dead_owner or stale)
            owner_identity = payload.get("owner_identity")
            if owner_check_required and owner_pid is not None and isinstance(owner_identity, Mapping):
                owner_identity_state = process_identity_state(
                    owner_pid,
                    expected_identity=owner_identity,
                )
            owner_dead = owner_identity_state == PROCESS_IDENTITY_VERIFIED_DEAD
            owner_alive = owner_identity_state == PROCESS_IDENTITY_ALIVE
            # A stale/dead-owner record with no identity proof is not safe to
            # abandon.  Persist the block so the next scheduler invocation
            # cannot launch a replacement scanner over an unknown PID.
            owner_identity_unconfirmed = bool(
                owner_check_required and owner_identity_state == PROCESS_IDENTITY_UNKNOWN
            )
            recovery_triggered = bool(stale or owner_dead or owner_identity_unconfirmed)
            if not recovery_triggered:
                # A fresh record whose owner identity is verified alive is
                # still active; there is nothing to recover.
                continue

            child_pid = payload.get("child_pid")
            try:
                child_pid_int = int(child_pid) if child_pid not in (None, "") else None
            except (TypeError, ValueError):
                child_pid_int = None
            child_identity = payload.get("child_identity")
            child_marker_present = bool(
                isinstance(child_identity, Mapping)
                and str(child_identity.get("process_start_marker") or "").strip()
            )
            recovery_fields: dict[str, Any] = {
                "recovery": {
                    "owner_dead": bool(owner_dead),
                    "stale": bool(stale),
                    "owner_identity_state": owner_identity_state,
                    "child_pid": child_pid_int,
                    "child_identity_verified": child_marker_present,
                    "child_identity_state": PROCESS_IDENTITY_UNKNOWN,
                    "child_verified_dead": False,
                    "child_termination": "not_attempted",
                }
            }
            recovery = recovery_fields["recovery"]
            reason = "supervisor_recovery_stale"
            termination_unconfirmed = False

            if owner_alive:
                # ``stale`` is only a verification trigger.  Do not kill or
                # abandon a manifest while its owner is identity-verified
                # alive; make the active ownership a durable blocker instead.
                reason = "supervisor_recovery_stale_owner_alive"
                recovery["owner_termination"] = "owner_still_alive"
                recovery["termination_unconfirmed"] = True
                termination_unconfirmed = True
                if child_pid_int is not None and child_marker_present:
                    try:
                        raw_child_identity = _query_process_identity(
                            child_pid_int,
                            expected_identity=child_identity,
                        )
                        child_state = _classify_process_identity(
                            raw_child_identity,
                            expected_identity=child_identity,
                        )
                    except Exception:
                        child_state = PROCESS_IDENTITY_UNKNOWN
                    recovery["child_identity_state"] = child_state
            elif owner_identity_unconfirmed:
                reason = "supervisor_recovery_owner_identity_unconfirmed"
                recovery["owner_termination"] = "termination_unconfirmed"
                recovery["termination_unconfirmed"] = True
                termination_unconfirmed = True
            elif owner_dead:
                reason = "supervisor_recovery_dead_owner"
                if child_pid_int is None or not child_marker_present:
                    # A missing child identity is not proof that no child
                    # exists (the supervisor may have crashed before its
                    # on_started callback).  Keep the run blocked rather than
                    # treating an unverified child as safely abandoned.
                    reason = "supervisor_recovery_child_identity_missing"
                    recovery["child_termination"] = "termination_unconfirmed"
                    recovery["termination_unconfirmed"] = True
                    termination_unconfirmed = True
                else:
                    try:
                        raw_child_identity = _query_process_identity(
                            child_pid_int,
                            expected_identity=child_identity,
                        )
                        child_state = _classify_process_identity(
                            raw_child_identity,
                            expected_identity=child_identity,
                        )
                    except Exception:
                        raw_child_identity = None
                        child_state = PROCESS_IDENTITY_UNKNOWN
                    recovery["child_identity_state"] = child_state
                    if child_state == PROCESS_IDENTITY_VERIFIED_DEAD:
                        recovery["child_termination"] = "verified_dead"
                        recovery["child_verified_dead"] = True
                    elif child_state == PROCESS_IDENTITY_UNKNOWN:
                        # Missing/unverified identity, query errors, and PID
                        # reuse are all durable blockers; never infer death
                        # from ``process_is_alive() is False``.
                        recovery["child_termination"] = "termination_unconfirmed"
                        recovery["termination_unconfirmed"] = True
                        termination_unconfirmed = True
                        expected_marker = str(child_identity.get("process_start_marker") or "").strip()
                        actual_marker = str((raw_child_identity or {}).get("process_start_marker") or "").strip()
                        if (
                            isinstance(raw_child_identity, Mapping)
                            and raw_child_identity.get("identity_verified") is True
                            and raw_child_identity.get("alive") is True
                            and expected_marker
                            and actual_marker
                            and expected_marker != actual_marker
                        ):
                            recovery["terminate_error_type"] = "ProcessIdentityMismatch"
                        else:
                            recovery["terminate_error_type"] = "ProcessIdentityUnconfirmed"
                    elif child_state == PROCESS_IDENTITY_ALIVE:
                        # A live child can be terminated only after its
                        # persisted identity matches.  Even a successful kill
                        # must still be followed by a fresh verified-dead
                        # query before ABANDONED is allowed.
                        try:
                            terminate_process_tree(child_pid_int, expected_identity=child_identity)
                            post_state = process_identity_state(
                                child_pid_int,
                                expected_identity=child_identity,
                            )
                            recovery["child_identity_state"] = post_state
                            if post_state == PROCESS_IDENTITY_VERIFIED_DEAD:
                                recovery["child_termination"] = "terminated_verified"
                                recovery["child_verified_dead"] = True
                            else:
                                recovery["child_termination"] = "termination_unconfirmed"
                                recovery["termination_unconfirmed"] = True
                                recovery["terminate_error_type"] = "ProcessIdentityUnconfirmed"
                                termination_unconfirmed = True
                        except Exception as exc:
                            recovery["child_termination"] = "termination_unconfirmed"
                            recovery["termination_unconfirmed"] = True
                            recovery["terminate_error_type"] = type(exc).__name__
                            termination_unconfirmed = True

            # The only path to ABANDONED is an identity-verified dead owner
            # together with an identity-verified dead (or successfully
            # terminated and re-verified) child.  Every other stale/dead-owner
            # outcome is a durable termination blocker.
            if owner_dead and recovery.get("child_verified_dead") is True and not termination_unconfirmed:
                recovered.append(store.mark_abandoned(reason=reason, **recovery_fields))
            else:
                recovery["termination_unconfirmed"] = True
                recovered.append(
                    store.transition(
                        "TERMINATION_UNCONFIRMED",
                        reason=reason,
                        ok=False,
                        **recovery_fields,
                    )
                )
        return recovered


def validate_artifact(
    path: str | Path,
    *,
    expected_sha256: str | None = None,
    min_bytes: int = 1,
    allowed_suffixes: Iterable[str] | None = None,
) -> dict[str, Any]:
    artifact = Path(path)
    if not artifact.is_file():
        raise ArtifactValidationError(f"artifact missing: {artifact}")
    size = artifact.stat().st_size
    if size < int(min_bytes):
        raise ArtifactValidationError(f"artifact is empty: {artifact}")
    if allowed_suffixes is not None and artifact.suffix.lower() not in {
        str(item).lower() for item in allowed_suffixes
    }:
        raise ArtifactValidationError(f"artifact suffix is not allowed: {artifact}")
    digest = sha256_file(artifact)
    if expected_sha256 and digest.lower() != str(expected_sha256).lower():
        raise ArtifactValidationError(f"artifact digest mismatch: {artifact}")
    return {"path": str(artifact), "size": size, "sha256": digest}


def validate_artifacts(
    artifacts: Mapping[str, str | Path] | Sequence[str | Path],
    *,
    expected_sha256: Mapping[str, str] | None = None,
    min_bytes: int = 1,
) -> dict[str, dict[str, Any]]:
    if isinstance(artifacts, Mapping):
        items = artifacts.items()
    else:
        items = ((Path(item).name, item) for item in artifacts)
    validated: dict[str, dict[str, Any]] = {}
    for name, path in items:
        validated[str(name)] = validate_artifact(
            path,
            expected_sha256=(expected_sha256 or {}).get(str(name)),
            min_bytes=min_bytes,
        )
    return validated


def _kill_process_tree_windows(pid: int) -> int:
    # taskkill is available on Windows.  ``/T`` is the important part: the
    # scanner can create Rust/network children that must not survive a timeout.
    result = subprocess.run(
        ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return int(getattr(result, "returncode", 1))


def terminate_process_tree(
    process: Any,
    *,
    grace_seconds: float = 5.0,
    expected_identity: Mapping[str, Any] | None = None,
) -> None:
    """Terminate a tree and require identity-confirmed death.

    ``taskkill`` returning is not proof that the original PID is gone (and a
    reused PID is actively dangerous).  Poll the recorded process-start marker
    after the command and fail closed when the marker cannot be disproved.
    """
    try:
        pid = int(getattr(process, "pid", process))
    except (TypeError, ValueError) as exc:
        raise ProcessTerminationUnconfirmed("process PID is missing or invalid") from exc

    # Never issue a tree kill against an unverified or reused PID.  In the
    # no-expected-identity form the fresh query becomes the expected identity
    # for this operation; callers with a persisted identity must provide a
    # fully verified marker explicitly.
    if expected_identity is not None and not isinstance(expected_identity, Mapping):
        raise ProcessTerminationUnconfirmed("expected process identity is missing")
    query_identity = expected_identity
    try:
        initial_actual = _query_process_identity(pid, expected_identity=expected_identity)
    except Exception as exc:
        raise ProcessTerminationUnconfirmed(
            f"process identity query failed pid={pid}"
        ) from exc
    initial_state = _classify_process_identity(initial_actual, expected_identity=expected_identity)
    if expected_identity is None and initial_state == PROCESS_IDENTITY_ALIVE:
        # Capture a verified identity while the process is alive.  A later
        # ERROR_INVALID_PARAMETER query can then be compared against this
        # marker instead of turning a bare PID into a death proof.
        query_identity = dict(initial_actual)
    if initial_state == PROCESS_IDENTITY_VERIFIED_DEAD:
        return
    if initial_state != PROCESS_IDENTITY_ALIVE:
        raise ProcessTerminationUnconfirmed(
            f"process identity is not verified alive pid={pid} state={initial_state}"
        )

    def _query_state() -> str:
        try:
            actual = _query_process_identity(pid, expected_identity=query_identity)
        except Exception as exc:
            raise ProcessTerminationUnconfirmed(
                f"process identity query failed pid={pid}"
            ) from exc
        return _classify_process_identity(actual, expected_identity=query_identity)

    def _original_handle_confirms_dead() -> bool:
        poll = getattr(process, "poll", None)
        if not callable(poll):
            return False
        try:
            return poll() is not None
        except Exception:
            return False

    if os.name == "nt":
        try:
            taskkill_code = _kill_process_tree_windows(pid)
        except Exception as exc:
            raise ProcessTerminationUnconfirmed(
                f"process tree termination failed pid={pid}"
            ) from exc
        if taskkill_code != 0:
            raise ProcessTerminationUnconfirmed(
                f"taskkill failed pid={pid} returncode={taskkill_code}"
            )
    else:
        try:
            process_group = os.getpgid(pid)
            os.killpg(process_group, signal.SIGTERM)
        except Exception as exc:
            # The initial query proved the PID alive, so a failed kill cannot
            # be reinterpreted as an already-dead child.
            raise ProcessTerminationUnconfirmed(
                f"process tree termination failed pid={pid}"
            ) from exc
        time.sleep(max(0.0, float(grace_seconds)))
        poll = getattr(process, "poll", None)
        try:
            still_running = callable(poll) and poll() is None
        except Exception as exc:
            raise ProcessTerminationUnconfirmed(
                f"process handle query failed pid={pid}"
            ) from exc
        if still_running:
            try:
                os.killpg(process_group, signal.SIGKILL)
            except Exception as exc:
                raise ProcessTerminationUnconfirmed(
                    f"process tree kill failed pid={pid}"
                ) from exc

    wait = getattr(process, "wait", None)
    if callable(wait):
        try:
            wait(timeout=max(1.0, float(grace_seconds)))
        except subprocess.TimeoutExpired as exc:
            raise ProcessTerminationUnconfirmed(
                f"process handle did not terminate pid={pid}"
            ) from exc
        except Exception as exc:
            raise ProcessTerminationUnconfirmed(
                f"process handle wait failed pid={pid}"
            ) from exc

    deadline = time.monotonic() + max(0.1, float(grace_seconds))
    while True:
        state = _query_state()
        if state == PROCESS_IDENTITY_VERIFIED_DEAD:
            return
        if state == PROCESS_IDENTITY_UNKNOWN:
            # A real Popen/Windows handle can prove its own child exited even
            # when a post-kill PID query no longer exposes a creation marker.
            # A bare PID has no such fallback and remains durably blocked.
            if _original_handle_confirms_dead():
                return
            raise ProcessTerminationUnconfirmed(
                f"process death query is unconfirmed pid={pid}"
            )
        if time.monotonic() >= deadline:
            raise ProcessTerminationUnconfirmed(
                f"process death could not be confirmed pid={pid}"
            )
        time.sleep(0.05)


def run_process_with_timeout(
    argv: Sequence[str],
    *,
    timeout_seconds: float,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    stdout: Any = None,
    stderr: Any = None,
    heartbeat: Any = None,
    poll_seconds: float = 1.0,
    on_started: Any = None,
) -> tuple[int, bool]:
    """Run a child and terminate its complete process tree on timeout."""
    kwargs: dict[str, Any] = {
        "cwd": str(cwd) if cwd is not None else None,
        "env": dict(env) if env is not None else None,
        "stdout": stdout,
        "stderr": stderr,
    }
    if os.name != "nt":
        kwargs["start_new_session"] = True
        process = subprocess.Popen(list(argv), **kwargs)
        job = None
    else:
        # Create the kill-on-close Job before CreateProcessW and attach it via
        # PROC_THREAD_ATTRIBUTE_JOB_LIST.  A suspended child is resumed only
        # after the kernel has associated it with the job; there is no
        # post-Popen orphan window.
        job = _WindowsJobObject()
        try:
            process = _create_process_w_in_job(list(argv), kwargs, job)
        except Exception:
            job.close()
            raise
    try:
        if on_started is not None:
            on_started(int(process.pid))
        deadline = time.monotonic() + max(0.01, float(timeout_seconds))
        while True:
            code = process.poll()
            if code is not None:
                return int(code), False
            if heartbeat is not None:
                heartbeat()
            if time.monotonic() >= deadline:
                terminate_process_tree(process)
                returncode = process.poll()
                return int(returncode if returncode is not None else -9), True
            time.sleep(max(0.05, float(poll_seconds)))
    except WindowsJobObjectError:
        terminate_process_tree(process)
        raise
    except Exception:
        terminate_process_tree(process)
        raise
    finally:
        if job is not None:
            job.close()


# Compatibility aliases used by small supervisor tests and downstream scripts.
run_with_timeout = run_process_with_timeout
kill_process_tree = terminate_process_tree
sha256_artifact = sha256_file
atomic_write_json = _atomic_write_json


__all__ = [
    "ArtifactValidationError",
    "CalendarDataError",
    "LockHeldError",
    "WindowsJobObjectError",
    "ProcessTerminationUnconfirmed",
    "PROCESS_IDENTITY_ALIVE",
    "PROCESS_IDENTITY_VERIFIED_DEAD",
    "PROCESS_IDENTITY_UNKNOWN",
    "process_identity",
    "process_identity_state",
    "process_is_alive",
    "MANIFEST_SCHEMA_VERSION",
    "ManifestTransitionError",
    "RunLock",
    "RunManifestStore",
    "TradingCalendar",
    "iso_now",
    "now_shanghai",
    "run_process_with_timeout",
    "run_with_timeout",
    "kill_process_tree",
    "sha256_artifact",
    "atomic_write_json",
    "sha256_bytes",
    "sha256_file",
    "terminate_process_tree",
    "validate_artifact",
    "validate_artifacts",
]
