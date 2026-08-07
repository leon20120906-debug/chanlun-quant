"""Cycle-wide MT5 runtime lock.

The terminal's file directory identifies a terminal instance.  A named
Windows mutex prevents two periodic runners from initialising that instance at
the same time; the small POSIX fallback keeps the module testable elsewhere.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

ERROR_ALREADY_EXISTS = 183


def _normalise_runtime_path(value: str | Path) -> str:
    text = os.path.abspath(os.path.expanduser(os.fspath(value)))
    return os.path.normcase(os.path.normpath(text))


class Mt5RuntimeLock:
    """Non-reentrant host-wide ver7 process lock."""

    def __init__(self, mt5_files_dir: str | Path) -> None:
        self.mt5_files_dir = _normalise_runtime_path(mt5_files_dir)
        # One global ver7 runner per host is safer than deriving identity from
        # a possibly wrong/default terminal path.
        self.lock_name = "Global\\ChanPyVer7Mt5Runtime"
        self._handle = None
        self._file = None

    @property
    def is_held(self) -> bool:
        return self._handle is not None or self._file is not None

    def acquire(self) -> bool:
        if self.is_held:
            return True
        if os.name == "nt":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, True, self.lock_name)
            if not handle:
                error = ctypes.get_last_error()
                raise OSError(error, f"CreateMutexW failed for {self.lock_name}")
            if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return False
            self._handle = (kernel32, handle)
            return True

        # POSIX fallback: retain the open descriptor so the kernel releases
        # the lock if the process exits unexpectedly.
        import fcntl  # type: ignore[import-not-found]
        lock_component = self.lock_name.rsplit("\\", 1)[-1]
        lock_path = Path(os.environ.get("TMPDIR") or "/tmp") / f"{lock_component}.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        file_obj = lock_path.open("a+")
        try:
            fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file_obj.close()
            return False
        self._file = file_obj
        return True

    def release(self) -> None:
        if self._handle is not None:
            kernel32, handle = self._handle
            try:
                kernel32.ReleaseMutex(handle)
            finally:
                kernel32.CloseHandle(handle)
                self._handle = None
            return
        if self._file is not None:
            import fcntl  # type: ignore[import-not-found]
            try:
                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
            finally:
                self._file.close()
                self._file = None

    def __enter__(self) -> "Mt5RuntimeLock":
        if not self.acquire():
            raise RuntimeError(f"MT5 runtime is already locked: {self.mt5_files_dir}")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.release()


__all__ = ["Mt5RuntimeLock"]
