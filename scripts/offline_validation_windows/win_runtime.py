"""Explicit Windows resource accounting and GC policy for the offline runner."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import hashlib
import json
from pathlib import Path
import platform
import sys


PROFILE_SCHEMA = "v66_windows_offline_profile_v1"
SCOPE = "after_imports_and_preflight_through_original_job_finally"
LEGACY_PROFILE_SHA256 = "ab1d1d0aa99e0eb5d90e917f74a1dbf935f2b028ef277d458b0a9561940257ef"
LEGACY_RUNNER_SHA256 = "40f29197784d38a849e2a2d70fa4cce1c96b55af231340cbe382e6a0ebbb1814"
CLOCK_TICKS_PER_SECOND = 10_000_000
ROOT = Path(__file__).resolve().parent

kernel = ct.WinDLL("kernel32", use_last_error=True)
kernel.GetCurrentProcess.argtypes = []
kernel.GetCurrentProcess.restype = wt.HANDLE
kernel.GetProcessTimes.argtypes = [wt.HANDLE] + [ct.POINTER(wt.FILETIME)] * 4
kernel.GetProcessTimes.restype = wt.BOOL
kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel.OpenProcess.restype = wt.HANDLE
kernel.CloseHandle.argtypes = [wt.HANDLE]
kernel.CloseHandle.restype = wt.BOOL
kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel.WaitForSingleObject.restype = wt.DWORD
kernel.SetProcessAffinityMask.argtypes = [wt.HANDLE, ct.c_size_t]
kernel.SetProcessAffinityMask.restype = wt.BOOL
kernel.GetProcessAffinityMask.argtypes = [wt.HANDLE, ct.POINTER(ct.c_size_t), ct.POINTER(ct.c_size_t)]
kernel.GetProcessAffinityMask.restype = wt.BOOL


class ProcessMemoryCounters(ct.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ct.c_size_t),
        ("WorkingSetSize", ct.c_size_t),
        ("QuotaPeakPagedPoolUsage", ct.c_size_t),
        ("QuotaPagedPoolUsage", ct.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ct.c_size_t),
        ("QuotaNonPagedPoolUsage", ct.c_size_t),
        ("PagefileUsage", ct.c_size_t),
        ("PeakPagefileUsage", ct.c_size_t),
        ("PrivateUsage", ct.c_size_t),
    ]


kernel.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ct.POINTER(ProcessMemoryCounters), wt.DWORD]
kernel.K32GetProcessMemoryInfo.restype = wt.BOOL


def utc():
    return datetime.now(timezone.utc).isoformat()


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".next")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def process_times(handle):
    stamps = [wt.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle, *(ct.byref(stamp) for stamp in stamps)):
        raise ct.WinError(ct.get_last_error())
    return [stamp.dwHighDateTime << 32 | stamp.dwLowDateTime for stamp in stamps]


def memory_counters(handle):
    counts = ProcessMemoryCounters(cb=ct.sizeof(ProcessMemoryCounters))
    if not kernel.K32GetProcessMemoryInfo(handle, ct.byref(counts), counts.cb):
        raise ct.WinError(ct.get_last_error())
    return counts


def process_metrics(handle):
    created, exited, kernel_ticks, user_ticks = process_times(handle)
    memory = memory_counters(handle)
    return {
        "creation_filetime": created,
        "exit_filetime": exited,
        "user_cpu_seconds": user_ticks / CLOCK_TICKS_PER_SECOND,
        "kernel_cpu_seconds": kernel_ticks / CLOCK_TICKS_PER_SECOND,
        "cpu_seconds": (user_ticks + kernel_ticks) / CLOCK_TICKS_PER_SECOND,
        "peak_working_set_bytes": memory.PeakWorkingSetSize,
        "peak_commit_bytes": memory.PeakPagefileUsage,
        "method": "Win32 GetProcessTimes and K32GetProcessMemoryInfo on the retained child handle",
    }


def peak_rss_kib():
    return memory_counters(kernel.GetCurrentProcess()).PeakWorkingSetSize // 1024


def process_is_live(pid, creation_filetime):
    handle = kernel.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        error = ct.get_last_error()
        if error == 87:  # ERROR_INVALID_PARAMETER for an expired PID
            return False
        raise ct.WinError(error)
    try:
        if process_times(handle)[0] != creation_filetime:
            return False
        state = kernel.WaitForSingleObject(handle, 0)
        if state == 0xFFFFFFFF:
            raise ct.WinError(ct.get_last_error())
        return state == 258  # WAIT_TIMEOUT
    finally:
        kernel.CloseHandle(handle)


def bind_cpu(index):
    process = kernel.GetCurrentProcess()
    mask, system = ct.c_size_t(), ct.c_size_t()
    if not kernel.GetProcessAffinityMask(process, ct.byref(mask), ct.byref(system)):
        raise ct.WinError(ct.get_last_error())
    target = 1 << index
    if target & mask.value != target:
        raise ValueError(f"Windows CPU {index} is outside the inherited affinity mask")
    if not kernel.SetProcessAffinityMask(process, target):
        raise ct.WinError(ct.get_last_error())
    return [index]


def bind_harness(source_root):
    offline = source_root / "scripts" / "offline_validation"
    legacy_path = offline / "gc7000_profile.json"
    if file_sha(legacy_path) != LEGACY_PROFILE_SHA256:
        raise ValueError("Frozen Linux profile differs from the attached snapshot")
    legacy = read_json(legacy_path)
    files = {legacy_path.name: LEGACY_PROFILE_SHA256}
    for entry in legacy["files"].values():
        files[entry["name"]] = entry["sha256"]
    if files["gc7000_run_symbol_full.py"] != LEGACY_RUNNER_SHA256:
        raise ValueError("Frozen input harness identity differs")
    if any(file_sha(offline / name) != expected for name, expected in files.items()):
        raise ValueError("Original runner, helper or observer differs from the attached snapshot")
    return files


def validate_profile(path, expected_sha, source_root, source_manifest, dataset_manifest):
    path = path.resolve()
    actual_sha = file_sha(path)
    if actual_sha != expected_sha.removeprefix("sha256:"):
        raise ValueError("Windows profile SHA-256 differs from the requested identity")
    profile = read_json(path)
    if profile["schema_version"] != PROFILE_SCHEMA or profile["scope"] != SCOPE:
        raise ValueError("Windows profile schema or activation scope differs")
    executable = Path(sys.executable).resolve()
    runtime = executable.with_name("python312.dll")
    actual_runtime = {
        "implementation": platform.python_implementation(),
        "version": platform.python_version(),
        "os": sys.platform,
        "machine": platform.machine(),
        "executable_sha256": file_sha(executable),
        "dll_sha256": file_sha(runtime),
    }
    if (sys.platform, platform.python_implementation(), platform.python_version()) != ("win32", "CPython", "3.12.14") \
            or actual_runtime != profile["interpreter"]:
        raise ValueError("Interpreter differs from the Windows profile")
    if profile["entry_thresholds"] != [700, 10, 10] or profile["gc_enabled"] is not True \
            or type(profile["threshold0"]) is not int or profile["threshold0"] not in (700, 7000):
        raise ValueError("Unrecognized Windows GC policy")
    if type(profile["cpu_index"]) is not int or not 0 <= profile["cpu_index"] < 64:
        raise ValueError("Invalid Windows CPU affinity")
    if file_sha(source_manifest) != profile["source_manifest_sha256"] \
            or read_json(source_manifest)["source_revision"] != profile["source_revision"] \
            or file_sha(dataset_manifest) != profile["dataset_manifest_sha256"]:
        raise ValueError("Windows profile source or dataset manifest differs")
    if bind_harness(source_root) != profile["frozen_linux_files"]:
        raise ValueError("Windows profile is not bound to the unchanged Linux harness")
    for name in ("win_runtime.py", "windows_run_symbol_full.py", "windows_supervisor.py"):
        if file_sha(ROOT / name) != profile["windows_files"][name]:
            raise ValueError(f"Windows offline code differs from the profile: {name}")
    return {**profile, "profile_path": str(path), "profile_sha256": actual_sha}


def gc_state():
    return {
        "thresholds": list(gc.get_threshold()),
        "enabled": gc.isenabled(),
        "debug": gc.get_debug(),
        "freeze_count": gc.get_freeze_count(),
        "callbacks": [id(callback) for callback in gc.callbacks],
    }


class GcSession:
    def __init__(self, binding, out):
        self.binding = binding
        self.events_path = out / "windows_gc_events.jsonl"
        self.events = []
        self.expected = {
            **gc_state(),
            "thresholds": [binding["threshold0"], *binding["entry_thresholds"][1:]],
        }

    def checkpoint(self, stage):
        event = {"stage": stage, "utc": utc(), "gc": gc_state()}
        self.events.append(event)
        with self.events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        if stage in ("active", "core_return") and event["gc"] != self.expected:
            raise RuntimeError(f"GC settings differ at {stage}")


@contextmanager
def applied_profile(binding, out):
    entry = gc_state()
    if entry["thresholds"] != binding["entry_thresholds"] or entry["enabled"] is not True:
        raise ValueError("GC entry settings differ from the Windows profile")
    manifest_path = out / "run_manifest.json"
    manifest_sha = file_sha(manifest_path)
    session = GcSession(binding, out)
    exception = None
    try:
        session.checkpoint("entry")
        gc.set_threshold(binding["threshold0"], *entry["thresholds"][1:])
        session.checkpoint("active")
        yield session
    except BaseException as exc:
        exception = repr(exc)
        raise
    finally:
        try:
            session.checkpoint("before_restore")
        finally:
            gc.set_threshold(*entry["thresholds"])
            if not gc.isenabled():
                gc.enable()
            session.checkpoint("restored")
            restored = gc_state() == entry
            unchanged = file_sha(manifest_path) == manifest_sha
            passed = (restored and unchanged and exception is None
                      and [event["stage"] for event in session.events]
                      == ["entry", "active", "core_return", "before_restore", "restored"]
                      and session.events[-2]["gc"] == session.expected)
            write_json(out / "windows_gc_receipt.json", {
                "schema_version": "v66_windows_offline_gc_receipt_v1",
                "profile_sha256": binding["profile_sha256"],
                "entry_restored": restored, "passed": passed, "exception": exception,
                "manifest_unchanged": unchanged, "manifest_sha256": manifest_sha,
                "events": session.events, "events_sha256": file_sha(session.events_path),
            })
            if exception is None and not passed:
                raise RuntimeError("Windows GC lifecycle receipt did not pass")
