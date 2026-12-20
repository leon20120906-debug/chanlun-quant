from __future__ import annotations

"""Persisted Windows handoff for the one-shot A-share daily runner."""

if __name__ == "__main__":
    raise SystemExit("A股分析与推送已停用。")

import contextlib
import ctypes
import hashlib
import json
import os
import sys
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from _paths import REPO_ROOT, add_project_paths  # noqa: E402
from a_share.worker_process import _launch_via_wmi  # noqa: E402

add_project_paths()

from a_share_scanner.production_runtime import (  # noqa: E402
    PROCESS_IDENTITY_ALIVE,
    PROCESS_IDENTITY_UNKNOWN,
    RunLock,
    atomic_write_json,
    iso_now,
    process_identity,
    process_identity_state,
)

try:
    from . import daily_code_bundle as code_bundle
    from . import run_daily_once as daily
except ImportError:  # pragma: no cover - direct BAT execution
    import daily_code_bundle as code_bundle  # type: ignore[no-redef]
    import run_daily_once as daily  # type: ignore[no-redef]


SCHEMA = "a_share_daily_durable_launch_v2"
WORKER_FLAG = "--_durable-worker"
TERMINAL_WORKER_STATES = {"TERMINAL", "FAILED", "AUTHORIZATION_REJECTED"}
BLOCKED_CREATION_STATES = {"WMI_FAILED", "IDENTITY_UNKNOWN", "LAUNCH_UNCERTAIN"}
ENVIRONMENT_ALLOWLIST = (
    "TEMP", "TMP", "TMPDIR", "PYTHONUTF8", "PYTHONIOENCODING",
    "PYTHONDONTWRITEBYTECODE", "A_SHARE_DIAGNOSTICS_ROOT", "PATH",
    "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "WINDIR", "COMSPEC",
)
PATH_ARGUMENTS = (
    ("--config", "config"),
    ("--calendar", "calendar"),
    ("--universe-csv", "universe_csv"),
    ("--cache-root", "cache_root"),
    ("--output-root", "output_root"),
    ("--state-root", "state_root"),
    ("--runtime-root", "runtime_root"),
    ("--telegram-config", "telegram_config"),
)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _argv_digest(argv: Sequence[str]) -> str:
    return "sha256:" + hashlib.sha256(_canonical(list(argv)).encode("utf-8")).hexdigest()


def _shared_read_bytes(path: Path) -> bytes:
    """Read an atomic JSON file without denying its producer rename/delete."""

    if os.name != "nt":
        return path.read_bytes()
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = kernel32.CreateFileW(
        str(path), 0x80000000, 0x00000001 | 0x00000002 | 0x00000004,
        None, 3, 0x80, None,
    )
    if handle in (None, ctypes.c_void_p(-1).value):
        error = int(ctypes.get_last_error())
        if error in (2, 3):
            raise FileNotFoundError(error, os.strerror(error), str(path))
        raise OSError(error, os.strerror(error), str(path))
    descriptor = msvcrt.open_osfhandle(int(handle), os.O_RDONLY)
    with os.fdopen(descriptor, "rb", closefd=True) as stream:
        return stream.read()


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(_shared_read_bytes(path).decode("utf-8-sig"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"JSON root must be an object: {path}")
    return payload


def _read_json_if_present(path: Path) -> dict[str, Any] | None:
    try:
        return _read_json(path)
    except FileNotFoundError:
        return None


def _process_in_job() -> dict[str, Any]:
    if os.name != "nt":
        return {"query_ok": True, "in_job": False}
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.IsProcessInJob.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL),
    ]
    kernel32.IsProcessInJob.restype = wintypes.BOOL
    value = wintypes.BOOL()
    ok = kernel32.IsProcessInJob(kernel32.GetCurrentProcess(), None, ctypes.byref(value))
    return {
        "query_ok": bool(ok),
        "in_job": bool(value.value) if ok else None,
        "error": None if ok else int(ctypes.get_last_error()),
    }


def _paths(launch_dir: Path) -> dict[str, Path]:
    return {
        "dir": launch_dir,
        "request": launch_dir / "launch_request.json",
        "input": launch_dir / "worker_input.json",
        "creation": launch_dir / "creation_receipt.json",
        "worker": launch_dir / "worker_receipt.json",
        "stdout": launch_dir / "worker.stdout.log",
        "stderr": launch_dir / "worker.stderr.log",
    }


def _summary(paths: Mapping[str, Path], payload: Mapping[str, Any], exit_code: int | None = None) -> str:
    return json.dumps({
        "launch_id": payload.get("launch_id"), "status": payload.get("status"),
        "run_id": payload.get("run_id"),
        "exit_code": payload.get("exit_code") if exit_code is None else exit_code,
        "worker_receipt": str(paths["worker"]),
    }, ensure_ascii=False)


def _wait(paths: Mapping[str, Path], creation: Mapping[str, Any]) -> int:
    pid = int(creation.get("worker_pid") or 0)
    expected = dict(creation.get("worker_identity") or {})
    while True:
        worker = _read_json_if_present(paths["worker"])
        if worker and str(worker.get("status") or "") in TERMINAL_WORKER_STATES:
            code = int(worker.get("exit_code") if worker.get("exit_code") is not None else 1)
            print(_summary(paths, worker, code), flush=True)
            return code
        identity_state = process_identity_state(pid, expected_identity=expected)
        if identity_state == PROCESS_IDENTITY_UNKNOWN:
            print(_summary(paths, {**creation, "status": "PROCESS_IDENTITY_UNKNOWN"}, 8), flush=True)
            return 8
        if identity_state != PROCESS_IDENTITY_ALIVE:
            time.sleep(0.2)
            worker = _read_json_if_present(paths["worker"])
            if worker and str(worker.get("status") or "") in TERMINAL_WORKER_STATES:
                code = int(worker.get("exit_code") if worker.get("exit_code") is not None else 1)
                print(_summary(paths, worker, code), flush=True)
                return code
            print(_summary(paths, {**creation, "status": "PROCESS_DISAPPEARED_WITHOUT_TERMINAL_RECEIPT"}, 9), flush=True)
            return 9
        time.sleep(2)


def _trade_date(args: Any) -> str:
    raw = str(args.trade_date or daily.now_shanghai().date().isoformat())
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return daily.now_shanghai().date().isoformat()


def _normalized_argv(argv: Sequence[str], args: Any, snapshot_date: str) -> list[str]:
    """Freeze the launch date and canonicalize its equivalent CLI spellings."""

    frozen_date = str(args.trade_date or snapshot_date)
    normalized: list[str] = []
    index = 0
    values = list(argv)
    while index < len(values):
        value = values[index]
        if value == "--trade-date":
            index += 2
            continue
        if value.startswith("--trade-date="):
            index += 1
            continue
        path_option = next((option for option, _field in PATH_ARGUMENTS if value == option), None)
        if path_option is not None:
            index += 2
            continue
        if any(value.startswith(option + "=") for option, _field in PATH_ARGUMENTS):
            index += 1
            continue
        normalized.append(value)
        index += 1
    normalized.extend(["--trade-date", frozen_date])
    # WMI starts the worker in REPO_ROOT, which may differ from the BAT
    # caller's current directory.  Resolve every Path argument now so the
    # durable handoff preserves the foreground CLI meaning exactly.
    for option, field in PATH_ARGUMENTS:
        normalized.extend([option, str(Path(getattr(args, field)).resolve())])
    return normalized


def _remap_frozen_inputs(argv: Sequence[str], bundle_root: Path) -> list[str]:
    """Replace only the two immutable input paths in normalized worker argv."""

    replacements = {
        "--config": str(
            bundle_root / "rust_core" / "config" / "a_share_daily_scanner.json"
        ),
        "--calendar": str(
            bundle_root
            / "rust_core"
            / "config"
            / "a_share_trading_calendar_2026.json"
        ),
    }
    remapped = list(argv)
    seen: set[str] = set()
    index = 0
    while index < len(remapped):
        option = remapped[index]
        if option in replacements:
            if index + 1 >= len(remapped):
                raise RuntimeError(f"normalized argv is missing a value for {option}")
            remapped[index + 1] = replacements[option]
            seen.add(option)
            index += 2
            continue
        index += 1
    if seen != set(replacements):
        raise RuntimeError("normalized argv is missing frozen config/calendar paths")
    return remapped


def _bundle_record(manifest: Mapping[str, Any]) -> dict[str, str]:
    record = {
        "bundle_id": str(manifest.get("bundle_id") or ""),
        "bundle_root": str(manifest.get("bundle_root") or ""),
        "manifest_path": str(manifest.get("manifest_path") or ""),
        "source_origin": str(manifest.get("source_origin") or ""),
    }
    if not all(record.values()):
        raise RuntimeError("code bundle manifest is missing launch identity fields")
    return record


def _business_module_origins(bundle_root: Path) -> dict[str, list[str]]:
    """Prove every loaded project module came from this frozen repo."""

    prefixes = (
        "_paths",
        "daily_code_bundle",
        "run_daily_once",
        "a_share_scanner",
        "chan_bsp",
        "chan_recursive_engine",
        "mt5_sync_support",
        "scripts.a_share",
    )
    origins: dict[str, list[str]] = {}
    violations: list[str] = []
    root = bundle_root.resolve()
    for name, module in sorted(sys.modules.items()):
        if not any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes):
            continue
        candidates: list[Path] = []
        module_file = getattr(module, "__file__", None)
        if module_file:
            candidates.append(Path(str(module_file)).resolve())
        module_path = getattr(module, "__path__", None)
        if module_path:
            candidates.extend(Path(str(item)).resolve() for item in module_path)
        if not candidates:
            continue
        rendered = [str(candidate) for candidate in candidates]
        origins[name] = rendered
        for candidate in candidates:
            try:
                candidate.relative_to(root)
            except ValueError:
                violations.append(f"{name}={candidate}")
    if violations:
        raise RuntimeError(
            "worker imported project modules outside the code bundle: "
            + ";".join(violations[:5])
        )
    return origins


def _validate_worker_bundle(bundle: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]]]:
    expected = {
        "bundle_id": str(bundle.get("bundle_id") or ""),
        "bundle_root": str(bundle.get("bundle_root") or ""),
        "manifest_path": str(bundle.get("manifest_path") or ""),
        "source_origin": str(bundle.get("source_origin") or ""),
    }
    if not all(expected.values()):
        raise RuntimeError("worker code bundle identity is incomplete")
    root = Path(expected["bundle_root"]).resolve()
    if root != REPO_ROOT.resolve():
        raise RuntimeError("worker repo root does not match the authorized code bundle")
    expected_entry = root / "scripts" / "a_share" / "run_daily_durable.py"
    if Path(__file__).resolve() != expected_entry:
        raise RuntimeError("worker entry point is not the frozen durable runner")
    manifest = code_bundle.verify_bundle(
        root,
        expected["manifest_path"],
        expected_id=expected["bundle_id"],
    )
    if str(manifest.get("source_origin") or "") != expected["source_origin"]:
        raise RuntimeError("worker code bundle source origin mismatch")
    return manifest, _business_module_origins(root)


def _existing_action(latest: Mapping[str, Any], trade_date: str, digest: str) -> tuple[str, dict[str, Path], dict[str, Any] | None]:
    launch_dir = Path(str(latest.get("launch_dir") or ""))
    if not launch_dir.is_absolute():
        return "uncertain", _paths(launch_dir), None
    paths = _paths(launch_dir)
    worker = _read_json_if_present(paths["worker"])
    if worker and str(worker.get("status") or "") in TERMINAL_WORKER_STATES:
        return "new", paths, None
    creation = _read_json_if_present(paths["creation"])
    if not creation or str(creation.get("status") or "") != "CREATED":
        return "uncertain", paths, creation
    state = process_identity_state(
        int(creation.get("worker_pid") or 0),
        expected_identity=dict(creation.get("worker_identity") or {}),
    )
    if state == PROCESS_IDENTITY_UNKNOWN:
        return "uncertain", paths, creation
    if state != PROCESS_IDENTITY_ALIVE:
        return "dead", paths, creation
    if (
        latest.get("schema_version") == SCHEMA
        and creation.get("schema_version") == SCHEMA
        and latest.get("trade_date") == trade_date
        and latest.get("argv_digest") == digest
    ):
        return "resume", paths, creation
    return "locked", paths, creation


def launch_and_wait(argv: Sequence[str]) -> int:
    args = daily._parser().parse_args(list(argv))
    runtime_root = Path(args.runtime_root).resolve()
    state_root = Path(args.state_root).resolve()
    trade_date = _trade_date(args)
    normalized_argv = _normalized_argv(argv, args, trade_date)
    digest = _argv_digest(normalized_argv)
    pointer = state_root / "daily_once" / "durable_latest_launch.json"
    with RunLock(state_root / "a_share_daily_durable_launch.lock"):
        latest = _read_json_if_present(pointer)
        action = "new"
        existing_paths: dict[str, Path] | None = None
        creation: dict[str, Any] | None = None
        if latest:
            action, existing_paths, creation = _existing_action(latest, trade_date, digest)
        if action in {"uncertain", "dead", "locked"}:
            code = {"uncertain": 7, "dead": 9, "locked": 5}[action]
            payload = dict(creation or latest or {})
            payload["status"] = {"uncertain": "LAUNCH_UNCERTAIN", "dead": "PROCESS_DISAPPEARED_WITHOUT_TERMINAL_RECEIPT", "locked": "LOCKED"}[action]
            print(_summary(existing_paths or _paths(runtime_root), payload, code), flush=True)
            return code
        if action == "resume":
            assert existing_paths is not None and creation is not None
            paths = existing_paths
            print(json.dumps({"launch_id": creation["launch_id"], "status": "RESUMED"}, ensure_ascii=False), flush=True)
        else:
            manifest = code_bundle.build_bundle(
                source_root=REPO_ROOT,
                bundle_base=runtime_root / "code_bundles",
                config_path=Path(args.config).resolve(),
                calendar_path=Path(args.calendar).resolve(),
            )
            bundle = _bundle_record(manifest)
            bundle_root = Path(bundle["bundle_root"]).resolve()
            worker_argv = _remap_frozen_inputs(normalized_argv, bundle_root)
            worker_digest = _argv_digest(worker_argv)
            launch_id = uuid.uuid4().hex
            paths = _paths(runtime_root / "launches" / trade_date / launch_id)
            paths["dir"].mkdir(parents=True, exist_ok=False)
            request = {"schema_version": SCHEMA, "launch_id": launch_id, "trade_date": trade_date,
                       "argv_digest": digest, "worker_argv_digest": worker_digest,
                       "code_bundle": bundle, "requested_at": iso_now()}
            environment = {key: os.environ[key] for key in ENVIRONMENT_ALLOWLIST if os.environ.get(key)}
            environment.setdefault("PYTHONUTF8", "1")
            environment.setdefault("PYTHONIOENCODING", "utf-8")
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            environment["A_SHARE_DIAGNOSTICS_ROOT"] = str(
                (paths["dir"] / "diagnostics").resolve()
            )
            atomic_write_json(paths["request"], request)
            atomic_write_json(paths["input"], {"schema_version": SCHEMA, "launch_id": launch_id,
                                                "argv": worker_argv,
                                                "worker_argv_digest": worker_digest,
                                                "code_bundle": bundle,
                                                "environment": environment})
            atomic_write_json(paths["creation"], {**request, "status": "LAUNCH_REQUESTED"})
            atomic_write_json(pointer, {**request, "status": "LAUNCH_REQUESTED", "launch_dir": str(paths["dir"])})
            try:
                result = _launch_via_wmi(
                    [sys.executable, "-B",
                     str(bundle_root / "scripts" / "a_share" / "run_daily_durable.py"),
                     WORKER_FLAG, str(paths["dir"])],
                    cwd=bundle_root,
                )
                identity = process_identity(result["process_id"])
                if identity.get("identity_verified") is not True or identity.get("alive") is not True:
                    creation = {**request, "status": "IDENTITY_UNKNOWN", "worker_pid": result["process_id"],
                                "worker_identity": identity, "finished_at": iso_now()}
                    atomic_write_json(paths["creation"], creation)
                    atomic_write_json(pointer, {**creation, "launch_dir": str(paths["dir"])})
                    print(_summary(paths, creation, 8), flush=True)
                    return 8
            except Exception as exc:
                creation = {**request, "status": "WMI_FAILED", "error_type": type(exc).__name__,
                            "finished_at": iso_now()}
                atomic_write_json(paths["creation"], creation)
                atomic_write_json(pointer, {**creation, "launch_dir": str(paths["dir"])})
                print(_summary(paths, creation, 7), flush=True)
                return 7
            creation = {**request, "status": "CREATED", "worker_pid": result["process_id"],
                        "worker_identity": identity, "wmi_return_value": result["return_value"],
                        "created_at": iso_now()}
            try:
                # CREATED is the worker's sole authorization.  Commit the
                # parent pointer first, publish authorization last, and do not
                # persist anything else in this branch after that commit.
                atomic_write_json(pointer, {**creation, "launch_dir": str(paths["dir"])})
                atomic_write_json(paths["creation"], creation)
            except Exception as exc:
                # Atomic replace may be ambiguous after an I/O exception.  Do
                # not overwrite authorization or retry process creation.
                print(_summary(paths, {**creation, "status": "LAUNCH_UNCERTAIN",
                                       "error_type": type(exc).__name__}, 7), flush=True)
                return 7
        assert creation is not None
    print(json.dumps({"launch_id": creation["launch_id"], "status": "CREATED",
                      "worker_pid": creation["worker_pid"]}, ensure_ascii=False), flush=True)
    return _wait(paths, creation)


def _await_authorization(paths: Mapping[str, Path], launch_id: str, identity: Mapping[str, Any]) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        creation = _read_json_if_present(paths["creation"])
        if creation and str(creation.get("status") or "") in BLOCKED_CREATION_STATES:
            raise RuntimeError("launcher rejected worker authorization")
        if creation and str(creation.get("status") or "") == "CREATED":
            expected = dict(creation.get("worker_identity") or {})
            if creation.get("launch_id") != launch_id or expected != dict(identity):
                raise RuntimeError("worker launch identity mismatch")
            if process_identity_state(os.getpid(), expected_identity=expected) != PROCESS_IDENTITY_ALIVE:
                raise RuntimeError("worker process identity is not verified")
            return
        time.sleep(0.1)
    raise TimeoutError("launcher authorization was not persisted")


def worker_main(launch_dir: Path) -> int:
    paths = _paths(launch_dir.resolve())
    paths["dir"].mkdir(parents=True, exist_ok=True)
    with paths["stdout"].open("a", encoding="utf-8", buffering=1) as stdout, \
            paths["stderr"].open("a", encoding="utf-8", buffering=1) as stderr, \
            contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        return _worker_main_redirected(paths)


def _worker_main_redirected(paths: Mapping[str, Path]) -> int:
    request = _read_json(paths["request"])
    worker_input = _read_json(paths["input"])
    launch_id = str(request.get("launch_id") or "")
    argv = worker_input.get("argv")
    if (
        request.get("schema_version") != SCHEMA
        or worker_input.get("schema_version") != SCHEMA
        or not launch_id
        or worker_input.get("launch_id") != launch_id
    ):
        return 10
    if not isinstance(argv, list) or not all(isinstance(item, str) for item in argv):
        return 10
    worker_digest = _argv_digest(argv)
    if (
        worker_digest != request.get("worker_argv_digest")
        or worker_digest != worker_input.get("worker_argv_digest")
    ):
        return 10
    requested_bundle = request.get("code_bundle")
    input_bundle = worker_input.get("code_bundle")
    if (
        not isinstance(requested_bundle, Mapping)
        or not isinstance(input_bundle, Mapping)
        or dict(requested_bundle) != dict(input_bundle)
    ):
        return 10
    environment = worker_input.get("environment")
    if not isinstance(environment, Mapping) or any(key not in ENVIRONMENT_ALLOWLIST for key in environment):
        return 10
    diagnostics_root = str((paths["dir"] / "diagnostics").resolve())
    if environment.get("A_SHARE_DIAGNOSTICS_ROOT") != diagnostics_root:
        return 10
    for key, value in environment.items():
        if isinstance(value, str):
            os.environ[str(key)] = value
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["A_SHARE_DIAGNOSTICS_ROOT"] = diagnostics_root
    identity = process_identity()
    started = {"schema_version": SCHEMA, "launch_id": launch_id, "status": "AWAITING_AUTHORIZATION",
               "worker_pid": os.getpid(), "worker_identity": identity,
               "argv_digest": request.get("argv_digest"),
               "worker_argv_digest": worker_digest,
               "code_bundle": dict(requested_bundle),
               "diagnostics_root": diagnostics_root,
               "job_membership": _process_in_job(), "started_at": iso_now()}
    atomic_write_json(paths["worker"], started)
    try:
        _await_authorization(paths, launch_id, identity)
    except Exception as exc:
        atomic_write_json(paths["worker"], {**started, "status": "AUTHORIZATION_REJECTED",
                                            "error_type": type(exc).__name__, "exit_code": 10,
                                            "finished_at": iso_now()})
        return 10
    try:
        manifest, module_origins = _validate_worker_bundle(requested_bundle)
        started.update({
            "bundle_verified": True,
            "bundle_file_count": len(dict(manifest.get("files") or {})),
            "module_origins": module_origins,
        })
        atomic_write_json(
            paths["worker"],
            {**started, "status": "BUNDLE_VERIFIED", "bundle_verified_at": iso_now()},
        )
    except Exception as exc:
        atomic_write_json(
            paths["worker"],
            {
                **started,
                "status": "FAILED",
                "failure_stage": "bundle_verification",
                "error_type": type(exc).__name__,
                "exit_code": 10,
                "finished_at": iso_now(),
            },
        )
        return 10
    bound: dict[str, Any] = {}

    def bind_run_receipt(path: Path) -> None:
        receipt = _read_json(path)
        bound.update({"run_receipt_path": str(path), "run_id": receipt.get("run_id")})
        atomic_write_json(paths["worker"], {**started, **bound, "status": "RUN_BOUND", "bound_at": iso_now()})

    error_type = ""
    try:
        exit_code = int(daily.main(list(argv), launch_id=launch_id, on_receipt_created=bind_run_receipt))
    except BaseException as exc:
        exit_code = 1
        error_type = type(exc).__name__
    terminal: dict[str, Any] = {**started, **bound, "status": "FAILED" if error_type else "TERMINAL",
                                "exit_code": exit_code, "finished_at": iso_now()}
    if error_type:
        terminal["error_type"] = error_type
    receipt_path = Path(str(bound.get("run_receipt_path") or ""))
    if receipt_path.is_file():
        try:
            receipt = _read_json(receipt_path)
            if receipt.get("launch_id") == launch_id:
                terminal.update({"run_id": receipt.get("run_id"), "daily_status": receipt.get("status"),
                                 "delivery_status": dict(receipt.get("delivery") or {}).get("status")})
        except Exception as exc:
            terminal["receipt_read_error_type"] = type(exc).__name__
    atomic_write_json(paths["worker"], terminal)
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    if values[:1] == [WORKER_FLAG]:
        return worker_main(Path(values[1])) if len(values) == 2 else 10
    return launch_and_wait(values)
