"""Read-only monitor for an A-share task already launched by the local scheduler."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any


_RUN_ID = re.compile(r"(?P<day>\d{4}-\d{2}-\d{2})-[0-9a-f]{32}")
_BUNDLE_ID = re.compile(r"[0-9a-f]{64}")
_TERMINAL = {"COMPLETE", "NO_CURRENT_DATA", "FAILED", "SUCCEEDED", "DELIVERY_UNCERTAIN"}
_FAILURE = {"NO_CURRENT_DATA", "FAILED", "DELIVERY_UNCERTAIN"}


def _read_shared(path: Path, *, limit: int = 16 * 1024 * 1024) -> bytes:
    """Read one file while permitting the worker's atomic replace/delete contract."""
    if os.name != "nt":
        data = path.read_bytes()
        if len(data) > limit:
            raise ValueError("file_too_large")
        return data
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.ReadFile.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    kernel.ReadFile.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise FileNotFoundError(path)
    try:
        length = ctypes.c_longlong()
        if not kernel.GetFileSizeEx(handle, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        size = length.value
        if not 0 <= size <= limit:
            raise ValueError("file_too_large")
        data = bytearray()
        while len(data) < size:
            chunk = ctypes.create_string_buffer(min(1024 * 1024, size - len(data)))
            count = wintypes.DWORD()
            if not kernel.ReadFile(handle, chunk, len(chunk), ctypes.byref(count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if count.value == 0:
                break
            data.extend(chunk.raw[: count.value])
        if len(data) != size:
            raise OSError("short_shared_read")
        return bytes(data)
    finally:
        kernel.CloseHandle(handle)


def _object(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = _read_shared(path)
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("json_object_required")
    return value, raw


def _process_state(identity: dict[str, Any]) -> str:
    from a_share_scanner.production_runtime import process_identity_state

    return process_identity_state(identity.get("pid"), expected_identity=identity)


def _verify_bundle(root: Path, request: dict[str, Any]) -> dict[str, Any]:
    bundle_id = str(request.get("bundle_id") or "")
    if not _BUNDLE_ID.fullmatch(bundle_id):
        raise ValueError("bundle_id_invalid")
    expected = root / "var/a_share/runtime/current_l0_bundles" / bundle_id
    if expected.resolve() != expected:
        raise ValueError("redirected_bundle")
    bundle_root = Path(str(request.get("bundle_root") or "")).resolve()
    manifest = Path(str(request.get("manifest_path") or "")).resolve()
    if bundle_root != expected / "repo" or manifest != expected / "manifest.json":
        raise ValueError("bundle_path_invalid")
    from a_share.daily_code_bundle import verify_bundle

    payload = verify_bundle(bundle_root, manifest, expected_id=bundle_id)
    if Path(str(payload.get("source_origin") or "")).resolve() != root:
        raise ValueError("bundle_origin_invalid")
    return payload


def _verify_daily(frozen_root: Path, run_dir: Path) -> dict[str, Any]:
    script = frozen_root / "scripts/a_share/current_daily.py"
    completed = subprocess.run(
        [
            str(Path(sys.executable).with_name("python.exe")) if os.name == "nt" else sys.executable, "-B", "-E", "-X", "utf8", str(script),
            "--verify-only", str(run_dir),
        ],
        cwd=str(run_dir),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=240,
        check=False,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError("verify_only_failed")
    lines = [line for line in completed.stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        raise RuntimeError("verify_only_missing_result")
    value = json.loads(lines[-1])
    if not isinstance(value, dict):
        raise RuntimeError("verify_only_invalid_result")
    return value


def _safe_result(status: str, *, ok: bool = False, **fields: Any) -> dict[str, Any]:
    return {"ok": bool(ok), "status": status, **fields}


def _validate_fixed(
    root: Path, mode: str, day: str, request: dict[str, Any], request_raw: bytes,
    creation: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    run_id = str(request.get("run_id") or "")
    if (
        request.get("trade_date") != day
        or request.get("purpose") != mode
        or not request.get("stock_revision")
        or not _RUN_ID.fullmatch(run_id)
        or not run_id.startswith(day + "-")
        or creation.get("run_id") != run_id
        or creation.get("request_sha256") != hashlib.sha256(request_raw).hexdigest()
    ):
        raise ValueError("launch_identity_invalid")
    identity = creation.get("identity")
    if (
        not isinstance(identity, dict)
        or identity.get("identity_verified") is not True
        or not isinstance(identity.get("pid"), int)
        or int(identity["pid"]) <= 0
        or not str(identity.get("process_start_marker") or "").isdigit()
    ):
        raise ValueError("worker_identity_invalid")
    bundle = _verify_bundle(root, request)
    return identity, bundle


def monitor(root: Path, mode: str, day: str) -> dict[str, Any]:
    """Track one existing task. It never launches, retries, sends, or writes."""
    root = Path(root).resolve()
    if mode not in {"intraday", "daily"} or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return _safe_result("INVALID_ARGUMENT")
    run_dir = (root / "var/output/a_share_current_l0" / mode / day).resolve()
    expected = root / "var/output/a_share_current_l0" / mode / day
    if run_dir != expected:
        return _safe_result("INVALID_PATH")
    timeout = float(os.environ.get(
        "CHAN_A_SHARE_MONITOR_TIMEOUT_SECONDS", "240" if mode == "intraday" else "10800"
    ))
    timeout = min(max(timeout, 5.0), 14400.0)
    deadline = time.monotonic() + timeout
    fixed = None
    last_status = "WAITING"

    while time.monotonic() < deadline:
        try:
            request, request_raw = _object(run_dir / "request.json")
            creation, _ = _object(run_dir / "creation.json")
            if fixed is None:
                identity, bundle = _validate_fixed(root, mode, day, request, request_raw, creation)
                fixed = request_raw, creation
            elif fixed != (request_raw, creation):
                return _safe_result("IDENTITY_CHANGED")
            receipt_path = run_dir / "run_receipt.json"
            if not receipt_path.is_file():
                if _process_state(identity) != "alive":
                    return _safe_result("WORKER_NOT_VERIFIED")
                last_status = "WAITING_FOR_RECEIPT"
                time.sleep(1.0)
                continue
            receipt, _ = _object(receipt_path)
            worker = receipt.get("worker")
            if (
                receipt.get("run_id") != request["run_id"]
                or receipt.get("trade_date") != day
                or receipt.get("stock_revision") != request["stock_revision"]
                or receipt.get("bundle_id") != request["bundle_id"]
                or not isinstance(worker, dict)
                or any(worker.get(k) != identity.get(k) for k in ("pid", "process_start_marker"))
            ):
                return _safe_result("RECEIPT_IDENTITY_INVALID")
            status = str(receipt.get("status") or "").upper()
            state = _process_state(identity)
            if state == "unknown":
                return _safe_result("PROCESS_IDENTITY_UNKNOWN")
            if status in _FAILURE:
                delivery = receipt.get("delivery") if isinstance(receipt.get("delivery"), dict) else {}
                return _safe_result(
                    status,
                    body_status=str(delivery.get("body_status") or "NOT_SENT"),
                    chart_status=str(delivery.get("chart_status") or "NOT_SENT"),
                    stage=str(receipt.get("stage") or ""),
                    report=str(run_dir),
                )
            if mode == "intraday" and status in {"RUNNING", "COMPLETE"}:
                if status == "RUNNING" and state != "alive":
                    return _safe_result("PROCESS_EXITED_WITHOUT_TERMINAL")
                return _safe_result(status, ok=True, report=str(run_dir))
            if mode == "daily" and status == "SUCCEEDED":
                bundle = _verify_bundle(root, request)
                verified = _verify_daily(Path(bundle["bundle_root"]), run_dir)
                if verified.get("status") != "VERIFIED" or verified != receipt.get("verification"):
                    return _safe_result("VERIFY_RESULT_MISMATCH", report=str(run_dir))
                delivery = receipt.get("delivery")
                if not isinstance(delivery, dict):
                    return _safe_result("DELIVERY_RECEIPT_MISSING", report=str(run_dir))
                body = str(delivery.get("body_status") or "")
                chart = str(delivery.get("chart_status") or "")
                if body not in {"SENT", "ALREADY_SENT"} or chart not in {"SENT", "ALREADY_SENT"}:
                    return _safe_result(
                        "DELIVERY_NOT_VERIFIED", body_status=body, chart_status=chart,
                        report=str(run_dir),
                    )
                return _safe_result(
                    "SUCCEEDED", ok=True, body_status=body, chart_status=chart,
                    success_count=int(receipt.get("success_count") or 0),
                    failure_count=int(receipt.get("failure_count") or 0),
                    buy_count=int(receipt.get("buy_count") or 0),
                    report=str(run_dir),
                )
            if status in _TERMINAL:
                return _safe_result("UNEXPECTED_TERMINAL_STATUS", report=str(run_dir))
            if state != "alive":
                return _safe_result("PROCESS_EXITED_WITHOUT_TERMINAL", report=str(run_dir))
            last_status = status or "WAITING"
        except FileNotFoundError:
            if (run_dir / "launch_failure.json").exists():
                return _safe_result("LAUNCH_FAILED")
            last_status = "WAITING_FOR_LAUNCH"
        except Exception:
            return _safe_result("INVALID_EVIDENCE", report=str(run_dir))
        time.sleep(10.0 if mode == "daily" else 2.0)
    return _safe_result("TIMEOUT", last_status=last_status, report=str(run_dir))


__all__ = ["monitor"]
