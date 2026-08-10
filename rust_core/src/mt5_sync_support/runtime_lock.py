"""Cycle-wide MT5 runtime lock.

The terminal's file directory identifies a terminal instance.  A named
Windows mutex prevents two periodic runners from initialising that instance at
the same time; the small POSIX fallback keeps the module testable elsewhere.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
from dataclasses import dataclass
from types import MappingProxyType
from pathlib import Path
from typing import Any, Mapping

ERROR_ALREADY_EXISTS = 183
_GUARD_FACTORY_SENTINEL = object()


def _normalise_runtime_path(value: str | Path) -> str:
    text = os.path.abspath(os.path.expanduser(os.fspath(value)))
    return os.path.normcase(os.path.normpath(text))


def sidepath_lock_scope(symbol_dir: str | Path, stub: str) -> str:
    """Return the canonical per-stub scope shared by engine and high-level."""

    return f"sidepath:{Path(symbol_dir).resolve()}:{str(stub)}"


class Mt5RuntimeLock:
    """Non-reentrant host-wide V8 process lock; the named mutex retains the Ver7 compatibility identifier."""

    def __init__(self, mt5_files_dir: str | Path, *, scope: str | None = None) -> None:
        self.mt5_files_dir = _normalise_runtime_path(mt5_files_dir)
        # One global V8 runner per host is safer than deriving identity from
        # a possibly wrong/default terminal path.
        if scope:
            scope_digest = hashlib.sha256(str(scope).encode("utf-8")).hexdigest()[:20]
            self.lock_name = f"Global\\ChanPyVer7Mt5Runtime_{scope_digest}"
        else:
            self.lock_name = "Global\\ChanPyVer7Mt5Runtime"  # compatibility mutex name
        self._handle = None
        self._file = None

    @property
    def is_held(self) -> bool:
        return self._handle is not None or self._file is not None

    def acquire(self) -> bool:
        if self.is_held:
            raise RuntimeError(f"MT5 runtime lock is already held: {self.mt5_files_dir}")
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

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        try:
            self.release()
        except BaseException as release_error:
            if exc_value is not None:
                try:
                    exc_value.add_note(f"runtime lock release failed: {release_error}")
                except Exception:
                    pass
                return False
            raise
        return False


@dataclass(init=False, frozen=True)
class SidepathRuntimeGuard:
    """Validated ownership token for one symbol side-path transaction.

    Callers pass this object, never a loose ``lock_already_held`` boolean, to
    avoid accidentally bypassing the outer lock for a different stub/path.
    """

    symbol_dir: Path
    stub: str
    runtime_lock: Mt5RuntimeLock
    _factory_token: object
    _recovery_summary: dict[str, Any] | None

    @classmethod
    def _from_factory(
        cls,
        symbol_dir: Path,
        stub: str,
        runtime_lock: Mt5RuntimeLock,
    ) -> "SidepathRuntimeGuard":
        instance = object.__new__(cls)
        object.__setattr__(instance, "symbol_dir", symbol_dir)
        object.__setattr__(instance, "stub", str(stub))
        object.__setattr__(instance, "runtime_lock", runtime_lock)
        object.__setattr__(instance, "_factory_token", _GUARD_FACTORY_SENTINEL)
        object.__setattr__(instance, "_recovery_summary", None)
        return instance

    def _assert_factory(self) -> None:
        if getattr(self, "_factory_token", None) is not _GUARD_FACTORY_SENTINEL:
            raise RuntimeError("invalid sidepath runtime guard factory token")

    @classmethod
    def create(cls, symbol_dir: str | Path, mt5_dir: str | Path, stub: str) -> "SidepathRuntimeGuard":
        resolved_symbol_dir = Path(symbol_dir).resolve()
        scope = sidepath_lock_scope(resolved_symbol_dir, stub)
        return cls._from_factory(
            resolved_symbol_dir,
            str(stub),
            Mt5RuntimeLock(mt5_dir, scope=scope),
        )

    @property
    def held(self) -> bool:
        try:
            self._assert_factory()
            return bool(self.runtime_lock.is_held)
        except RuntimeError:
            return False

    @property
    def recovery_summary(self) -> Mapping[str, Any] | None:
        self._assert_factory()
        if self._recovery_summary is None:
            return None
        return MappingProxyType(dict(self._recovery_summary))

    @property
    def recovery_happened(self) -> bool:
        summary = self.recovery_summary or {}
        return bool(int(summary.get("recovered") or 0) or int(summary.get("committed_cleaned") or 0))

    def recover_and_validate(
        self,
        state_root: str | Path,
        stub: str,
        *,
        labels: tuple[str, ...] | None = None,
    ) -> Mapping[str, Any]:
        """Perform and prove cross-label recovery while this guard is held.

        The summary is deliberately not caller-supplied.  The guard always
        invokes the durable WAL implementation directly, so callers cannot
        inject a fake clean result.
        """

        self._assert_factory()
        self.assert_scope(state_root, stub)
        if not self.held:
            raise RuntimeError("sidepath runtime guard must be held before recovery")
        # Import lazily to keep runtime_lock independent of transaction
        # module import order (the transaction never imports this module).
        from .sidepath_transaction import (
            assert_recovery_summary_clean,
            recover_incomplete_sidepath_transactions,
        )
        recovery_kwargs: dict[str, Any] = {"stub": str(stub), "force_live": True}
        if labels is not None:
            recovery_kwargs["labels"] = labels
        summary = recover_incomplete_sidepath_transactions(Path(state_root), **recovery_kwargs)
        clean = assert_recovery_summary_clean(summary)
        object.__setattr__(self, "_recovery_summary", dict(clean))
        return self.recovery_summary or MappingProxyType({})

    def acquire(self) -> "SidepathRuntimeGuard":
        self._assert_factory()
        if not self.runtime_lock.acquire():
            raise RuntimeError(f"sidepath runtime lock unavailable: {self.symbol_dir}")
        return self

    def assert_scope(self, symbol_dir: str | Path, stub: str) -> None:
        self._assert_factory()
        expected = sidepath_lock_scope(Path(symbol_dir).resolve(), stub)
        if not self.held or expected != sidepath_lock_scope(self.symbol_dir, self.stub):
            raise RuntimeError("sidepath runtime guard is not held")
        if expected != sidepath_lock_scope(self.symbol_dir, self.stub) or str(stub) != self.stub:
            raise RuntimeError("sidepath runtime guard scope mismatch")

    def release(self) -> None:
        self._assert_factory()
        self.runtime_lock.release()

    def __enter__(self) -> "SidepathRuntimeGuard":
        return self.acquire()

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        try:
            self.release()
        except BaseException as release_error:
            if exc_value is not None:
                try:
                    exc_value.add_note(f"sidepath guard release failed: {release_error}")
                except Exception:
                    pass
                return False
            raise
        return False


__all__ = ["Mt5RuntimeLock", "SidepathRuntimeGuard", "sidepath_lock_scope"]
