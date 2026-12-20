"""Production-style orchestration for the additive L0→L4 side-path."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .same_level_delivery import (
    _display_revision,
    _manifest_revision,
    _structural_revision,
    audit_lifecycle_metadata,
    build_authoritative_l0_to_l4_outcome,
    build_l0_to_l4_delivery,
    sidepath_algorithm_revision,
    write_l0_to_l4_delivery,
)
from .same_level_recursive import ANALYSIS_CHAIN, validate_same_level_state
from .same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _revision(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _baseline_manifest_revision(previous_manifest: Mapping[str, Any] | None) -> str:
    previous = dict(previous_manifest or {})
    lifecycle = previous.get("audit_lifecycle")
    lifecycle = dict(lifecycle) if isinstance(lifecycle, Mapping) else {}
    if bool(previous.get("baseline_not_current")) or bool(lifecycle.get("baseline_not_current")):
        carried = str(
            lifecycle.get("baseline_manifest_revision")
            or previous.get("baseline_manifest_revision")
            or ""
        )
        if carried:
            return carried
    return str(previous.get("revision") or "")


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".tmp", dir=str(destination.parent))
    os.close(fd)
    temp = Path(temp_name)
    try:
        shutil.copyfile(source, temp)
        for attempt in range(5):
            try:
                os.replace(temp, destination)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _posix_process_creation_token(pid: int) -> str | None:
    stat_path = Path("/proc") / str(pid) / "stat"
    try:
        text = stat_path.read_text(encoding="utf-8")
        closing = text.rfind(")")
        if closing < 0:
            return None
        fields = text[closing + 2 :].split()
        return fields[19] if len(fields) > 19 else None
    except (OSError, UnicodeError, IndexError):
        return None


def _windows_process_identity(pid: int) -> dict[str, Any]:
    """Probe a Windows PID without ``os.kill(pid, 0)`` side effects."""

    import ctypes

    process_query_limited_information = 0x1000
    synchronize = 0x00100000
    still_active = 259
    wait_timeout = 0x00000102
    handle = None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(
            process_query_limited_information | synchronize,
            False,
            int(pid),
        )
        if not handle:
            error = ctypes.get_last_error()
            if error in {5, 87}:
                return {"alive": None, "creation_token": None, "probe": f"open_process:{error}"}
            return {"alive": False, "creation_token": None, "probe": f"open_process:{error}"}
        exit_code = ctypes.c_uint32()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return {"alive": None, "creation_token": None, "probe": "exit_code_unknown"}
        alive = bool(kernel32.WaitForSingleObject(handle, 0) == wait_timeout and exit_code.value == still_active)

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

        creation = _FILETIME()
        exit_time = _FILETIME()
        kernel_time = _FILETIME()
        user_time = _FILETIME()
        token: str | None = None
        if kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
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
    try:
        os.kill(value, 0)
    except PermissionError:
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


class _SidepathJobLock:
    """Process-held advisory lock; the stable inode is never replaced/deleted."""

    def __init__(self, path: Path, handle: Any, owner_token: str) -> None:
        self.path = Path(path)
        self.handle = handle
        self.owner_token = str(owner_token)
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl  # type: ignore[import-not-found]

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            try:
                self.handle.close()
            finally:
                self._released = True

    def __enter__(self) -> "_SidepathJobLock":
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        try:
            self.release()
        except BaseException as release_error:
            if exc_value is not None:
                try:
                    exc_value.add_note(f"sidepath job lock release failed: {release_error}")
                except Exception:
                    pass
                return False
            raise
        return False


def _write_lock_metadata(handle: Any, payload: bytes) -> None:
    handle.seek(0)
    handle.truncate()
    handle.write(payload)
    handle.flush()
    os.fsync(handle.fileno())


def _acquire_lock(lock_path: Path, *, stale_lock_seconds: int) -> _SidepathJobLock:
    """Acquire a stable-inode advisory lock before touching any job state.

    ``stale_lock_seconds`` remains a compatibility parameter only.  An OS
    lock has no stale-file takeover race: process exit releases it atomically.
    Existing metadata is diagnostic and is never consulted to decide
    ownership, so corrupt metadata cannot poison a healthy mutex.
    """

    del stale_lock_seconds
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            # ``msvcrt.locking`` locks a byte range starting at the current
            # offset.  Keep one byte in the stable inode even when metadata
            # has not yet been written.
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # type: ignore[import-not-found]

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError) as exc:
        handle.close()
        raise RuntimeError(f"sidepath job already locked: {lock_path}") from exc

    owner_token = uuid.uuid4().hex
    try:
        try:
            process_identity = _process_identity(os.getpid())
        except Exception as exc:  # diagnostic only; never poison the mutex
            process_identity = {
                "pid": os.getpid(),
                "alive": None,
                "creation_token": None,
                "probe": f"metadata_probe_error:{type(exc).__name__}",
            }
        payload = json.dumps(
            {
                "pid": os.getpid(),
                "owner_token": owner_token,
                "creation_token": process_identity.get("creation_token"),
                "process_identity": process_identity,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        _write_lock_metadata(handle, payload)
    except BaseException:
        _SidepathJobLock(lock_path, handle, owner_token).release()
        raise
    return _SidepathJobLock(lock_path, handle, owner_token)


def _release_lock(lock_path: Path, lock_handle: Any) -> None:
    """Release only the advisory handle owned by this process."""

    del lock_path  # retained for compatibility with the old helper signature
    if isinstance(lock_handle, _SidepathJobLock):
        lock_handle.release()


def _input_rows(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in segments]


def _required_cached_files(output_dir: Path, stub: str) -> list[Path]:
    return [
        output_dir / f"{stub}_{level}_sidepath.json"
        for level in ("L0", "L1", "L2", "L3", "L4")
    ] + [
        output_dir / f"{stub}_{level}_centers_sidepath.json"
        for level in ("L0", "L1", "L2", "L3", "L4")
    ] + [
        output_dir / f"{stub}_{level}.json"
        for level in ("L0", "L1", "L2", "L3", "L4")
    ] + [
        output_dir / f"{stub}_{level}_centers.json"
        for level in ("L0", "L1", "L2", "L3", "L4")
    ] + [
        output_dir / f"{stub}_L0_to_L4_sidepath_full.json",
        output_dir / f"{stub}_mt5_display.json",
        output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json",
        output_dir / f"{stub}_L0_to_L4_sidepath_provenance.json",
        output_dir / f"{stub}_L0_to_L4_sidepath_anomalies.json",
        output_dir / f"{stub}_generation.json",
    ]


def _cached_outputs_are_valid(output_dir: Path, stub: str) -> bool:
    """Reject incomplete, unreadable, or internally corrupted cache entries."""
    paths = _required_cached_files(output_dir, stub)
    if not all(path.is_file() and path.stat().st_size > 0 for path in paths):
        return False
    try:
        payloads: dict[str, dict[str, Any]] = {}
        for path in paths:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return False
            payloads[path.name] = payload
            if "revision" in payload:
                revision = payload.get("revision")
                if isinstance(payload.get("segments"), list):
                    source: Any = payload["segments"]
                elif isinstance(payload.get("centers"), list):
                    source = payload["centers"]
                else:
                    source = {key: value for key, value in payload.items() if key != "revision"}
                expected = _revision(source)
                if any(path.name.endswith(f"_{level}_sidepath.json") for level in ("L0", "L1", "L2", "L3", "L4")):
                    expected = _structural_revision(source)
                elif path.name.endswith("_L0_to_L4_sidepath_manifest.json"):
                    expected = _manifest_revision(source)
                elif path.name.endswith("_mt5_display.json"):
                    expected = _display_revision(source)
                if str(revision) != expected:
                    return False
        full_path = output_dir / f"{stub}_L0_to_L4_sidepath_full.json"
        full_bundle = payloads[full_path.name]
        if not bool(validate_l0_to_l4_sidepath_bundle(full_bundle).get("passed")):
            return False
        for level in ("L0", "L1", "L2", "L3", "L4"):
            if payloads[f"{stub}_{level}_sidepath.json"] != (full_bundle.get("levels") or {}).get(level):
                return False
            if payloads[f"{stub}_{level}.json"] != (full_bundle.get("mt5_segments_by_level") or {}).get(level):
                return False
            if payloads[f"{stub}_{level}_centers.json"] != (full_bundle.get("mt5_centers_by_level") or {}).get(level):
                return False
            standalone_centers = payloads[f"{stub}_{level}_centers_sidepath.json"]
            if standalone_centers.get("centers") != (full_bundle.get("centers_by_level") or {}).get(level):
                return False
        if payloads[f"{stub}_mt5_display.json"] != full_bundle.get("mt5_combined_display"):
            return False
        if payloads[f"{stub}_generation.json"] != full_bundle.get("mt5_generation"):
            return False
        if payloads[f"{stub}_L0_to_L4_sidepath_manifest.json"] != full_bundle.get("manifest"):
            return False
        if payloads[f"{stub}_L0_to_L4_sidepath_provenance.json"].get("rows") != full_bundle.get("provenance"):
            return False
        if payloads[f"{stub}_L0_to_L4_sidepath_anomalies.json"].get("rows") != full_bundle.get("anomalies"):
            return False
        current_bundle = _load_current_sidepath_bundle(output_dir, stub)
        return bool(validate_l0_to_l4_sidepath_bundle(current_bundle).get("passed"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False


def _cached_incremental_outputs_are_valid(output_dir: Path, stub: str) -> bool:
    """Validate current per-level outputs without requiring the old full audit."""
    paths = [
        path
        for path in _required_cached_files(output_dir, stub)
        if not path.name.endswith("_L0_to_L4_sidepath_full.json")
    ]
    if not all(path.is_file() and path.stat().st_size > 0 for path in paths):
        return False
    try:
        for path in paths:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return False
            revision = payload.get("revision")
            if not revision:
                continue
            if isinstance(payload.get("segments"), list):
                source: Any = payload["segments"]
            elif isinstance(payload.get("centers"), list):
                source = payload["centers"]
            else:
                source = {key: value for key, value in payload.items() if key != "revision"}
            expected = _revision(source)
            if any(path.name.endswith(f"_{level}_sidepath.json") for level in ("L0", "L1", "L2", "L3", "L4")):
                expected = _structural_revision(source)
            elif path.name.endswith("_L0_to_L4_sidepath_manifest.json"):
                expected = _manifest_revision(source)
            elif path.name.endswith("_mt5_display.json"):
                expected = _display_revision(source)
            if str(revision) != expected:
                return False
        current_bundle = _load_current_sidepath_bundle(output_dir, stub)
        return bool(validate_l0_to_l4_sidepath_bundle(current_bundle).get("passed"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False


def _current_pending_analysis_payload(
    level_payload: Mapping[str, Any], level: str
) -> dict[str, Any]:
    evidence = level_payload.get("pending_analysis_evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError(f"{level}: missing current pending analysis evidence")
    core = {key: value for key, value in evidence.items() if key != "revision"}
    if evidence.get("schema_version") != "same_level_pending_analysis_evidence_v1":
        raise ValueError(f"{level}: invalid pending analysis evidence schema")
    if str(evidence.get("level") or "") != level:
        raise ValueError(f"{level}: pending analysis evidence level mismatch")
    if str(evidence.get("revision") or "") != _revision(core):
        raise ValueError(f"{level}: pending analysis evidence revision mismatch")

    watch_rows = level_payload.get("watch_segments")
    if not isinstance(watch_rows, list) or any(
        not isinstance(row, Mapping) for row in watch_rows
    ):
        raise ValueError(f"{level}: invalid current watch segment evidence")
    watch_by_idx = {
        int(row.get("idx", -1)): row
        for row in watch_rows
        if row.get("idx") is not None
    }
    if str(evidence.get("watch_segment_revision") or "") != str(
        level_payload.get("watch_segment_revision") or ""
    ) or str(level_payload.get("watch_segment_revision") or "") != _revision(
        watch_rows
    ):
        raise ValueError(f"{level}: pending evidence watch revision mismatch")
    try:
        source_indices = [
            int(value) for value in evidence.get("source_segment_indices") or []
        ]
    except (TypeError, ValueError):
        source_indices = []
    if source_indices and source_indices != list(
        range(source_indices[0], source_indices[-1] + 1)
    ):
        raise ValueError(f"{level}: pending source indices are not contiguous")
    if any(index not in watch_by_idx for index in source_indices):
        raise ValueError(f"{level}: pending source escapes current watch numbering")
    pending = evidence.get("final_boundary_pending_units")
    if not isinstance(pending, list) or any(
        not isinstance(unit, Mapping) for unit in pending
    ):
        raise ValueError(f"{level}: invalid pending unit evidence")
    seen_indices: set[int] = set()
    for unit in pending:
        try:
            indices = [int(value) for value in unit.get("segment_indices") or []]
        except (TypeError, ValueError):
            indices = []
        if not indices or indices != list(range(indices[0], indices[-1] + 1)):
            raise ValueError(f"{level}: pending evidence indices are not contiguous")
        if any(index not in watch_by_idx for index in indices):
            raise ValueError(f"{level}: pending evidence escapes current watch numbering")
        if seen_indices.intersection(indices):
            raise ValueError(f"{level}: pending evidence indices overlap")
        seen_indices.update(indices)
        side = str(unit.get("boundary_pending_side") or "")
        if side not in {"prefix", "suffix"}:
            raise ValueError(f"{level}: invalid pending evidence side")
        if not source_indices:
            raise ValueError(f"{level}: pending unit lacks current source evidence")
        if side == "prefix" and indices[0] != source_indices[0]:
            raise ValueError(f"{level}: pending prefix is not at current source boundary")
        if side == "suffix" and indices[-1] != source_indices[-1]:
            raise ValueError(f"{level}: pending suffix is not at current source boundary")
        if (
            str(unit.get("unit_type") or "") != "boundary_pending"
            or unit.get("is_sure") is not False
            or unit.get("recursive_projection_blocked") is not True
            or str(unit.get("direction") or "") not in {"up", "down"}
        ):
            raise ValueError(f"{level}: invalid pending unit semantics")
    return {
        "segments": [dict(watch_by_idx[index]) for index in source_indices],
        "final_boundary_pending_units": [dict(unit) for unit in pending],
    }


def _current_authoritative_chain_evidence(
    level_payload: Mapping[str, Any],
    level: str,
    *,
    expected_revision: str,
) -> dict[str, Any]:
    evidence = level_payload.get("authoritative_chain_evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError(f"{level}: missing current authoritative chain evidence")
    core = {key: value for key, value in evidence.items() if key != "revision"}
    if evidence.get("schema_version") != (
        "same_level_authoritative_chain_evidence_v1"
    ):
        raise ValueError(f"{level}: invalid authoritative chain evidence schema")
    if str(evidence.get("analysis_chain") or "") != ANALYSIS_CHAIN:
        raise ValueError(f"{level}: authoritative chain marker mismatch")
    if str(evidence.get("level") or "") != level:
        raise ValueError(f"{level}: authoritative chain evidence level mismatch")
    revision = str(evidence.get("revision") or "")
    if not revision or revision != _revision(core):
        raise ValueError(f"{level}: authoritative chain evidence revision mismatch")
    if revision != str(expected_revision or ""):
        raise ValueError(
            f"{level}: authoritative chain evidence is not manifest-bound"
        )
    entry = evidence.get("entry")
    if entry is not None:
        if not isinstance(entry, Mapping):
            raise ValueError(f"{level}: authoritative report entry is invalid")
        if str(entry.get("level") or "") != level:
            raise ValueError(f"{level}: authoritative report entry level mismatch")
        if not isinstance(entry.get("payload"), Mapping):
            raise ValueError(f"{level}: authoritative report payload is invalid")
        if not isinstance(entry.get("next_segments"), list):
            raise ValueError(f"{level}: authoritative WATCH projection is invalid")
        if not isinstance(entry.get("formal_next_segments"), list):
            raise ValueError(f"{level}: authoritative formal projection is invalid")
    return dict(evidence)


def _load_current_sidepath_bundle(output_dir: Path, stub: str) -> dict[str, Any]:
    """Rebuild a current bundle from the manifest-bound per-level outputs.

    Authoritative incremental runs intentionally retain the previous full audit
    file as a baseline.  Cache-hit and official publication must therefore
    never load ``*_sidepath_full.json``; the current per-level/MT5/provenance
    files are the only admissible source for a current bundle.
    """
    output_dir = Path(output_dir)
    manifest = json.loads(
        (output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json").read_text(encoding="utf-8")
    )
    levels: dict[str, Any] = {}
    centers: dict[str, list[Any]] = {}
    watch_segments: dict[str, list[Any]] = {}
    watch_centers: dict[str, list[Any]] = {}
    mt5_segments: dict[str, Any] = {}
    mt5_centers: dict[str, Any] = {}
    analysis_levels: list[dict[str, Any]] = []
    authoritative_evidence: list[dict[str, Any]] = []
    evidence_revisions = manifest.get("analysis_chain_evidence_revisions") or {}
    is_single_chain = str(manifest.get("analysis_chain") or "") == ANALYSIS_CHAIN
    if is_single_chain and not isinstance(evidence_revisions, Mapping):
        raise ValueError("manifest authoritative chain evidence revisions are invalid")
    for level in ("L0", "L1", "L2", "L3", "L4"):
        levels[level] = json.loads(
            (output_dir / f"{stub}_{level}_sidepath.json").read_text(encoding="utf-8")
        )
        watch_segments[level] = list(levels[level].get("watch_segments") or [])
        analysis_levels.append(
            {
                "level": level,
                "payload": _current_pending_analysis_payload(levels[level], level),
            }
        )
        if is_single_chain:
            authoritative_evidence.append(
                _current_authoritative_chain_evidence(
                    levels[level],
                    level,
                    expected_revision=str(evidence_revisions.get(level) or ""),
                )
            )
        center_payload = json.loads(
            (output_dir / f"{stub}_{level}_centers_sidepath.json").read_text(encoding="utf-8")
        )
        centers[level] = list(center_payload.get("centers") or [])
        watch_centers[level] = list(center_payload.get("watch_centers") or [])
        mt5_segments[level] = json.loads(
            (output_dir / f"{stub}_{level}.json").read_text(encoding="utf-8")
        )
        mt5_centers[level] = json.loads(
            (output_dir / f"{stub}_{level}_centers.json").read_text(encoding="utf-8")
        )
    mt5_display = json.loads(
        (output_dir / f"{stub}_mt5_display.json").read_text(encoding="utf-8")
    )
    mt5_generation = json.loads(
        (output_dir / f"{stub}_generation.json").read_text(encoding="utf-8")
    )
    provenance = json.loads(
        (output_dir / f"{stub}_L0_to_L4_sidepath_provenance.json").read_text(encoding="utf-8")
    )
    anomalies = json.loads(
        (output_dir / f"{stub}_L0_to_L4_sidepath_anomalies.json").read_text(encoding="utf-8")
    )
    if is_single_chain:
        envelopes = [
            {
                "schema_version": evidence.get("report_schema_version"),
                "symbol": evidence.get("report_symbol"),
                "requested_max_level": evidence.get("requested_max_level"),
                **({"output_scope": evidence["output_scope"]} if "output_scope" in evidence else {}),
                "rules": evidence.get("report_rules"),
                "highest_materialized_level": evidence.get(
                    "highest_materialized_level"
                ),
            }
            for evidence in authoritative_evidence
        ]
        if not envelopes or any(envelope != envelopes[0] for envelope in envelopes[1:]):
            raise ValueError("authoritative chain report envelope mismatch")
        analysis_report = {
            **envelopes[0],
            "levels": [
                dict(evidence["entry"])
                for evidence in authoritative_evidence
                if isinstance(evidence.get("entry"), Mapping)
            ],
        }
    else:
        analysis_report = {
            "schema_version": "same_level_current_pending_analysis_v1",
            "levels": analysis_levels,
        }
    return {
        "schema_version": "same_level_l0_to_l4_sidepath_bundle_v1",
        "generated_at": str(manifest.get("generated_at") or ""),
        "symbol": str(manifest.get("symbol") or ""),
        "base_level": str(manifest.get("base_level") or ""),
        "status": str(manifest.get("status") or "complete"),
        "manifest": manifest,
        "levels": levels,
        "watch_segments_by_level": watch_segments,
        "centers_by_level": centers,
        "watch_centers_by_level": watch_centers,
        "mt5_segments_by_level": mt5_segments,
        "mt5_centers_by_level": mt5_centers,
        "mt5_combined_display": mt5_display,
        "mt5_generation": mt5_generation,
        "provenance": list(provenance.get("rows") or []),
        "anomalies": list(anomalies.get("rows") or []),
        "analysis_report": analysis_report,
        "contract_validation": dict(manifest.get("contract_validation") or {}),
    }


def _mt5_publish_sources(output_dir: Path, stub: str) -> list[Path]:
    """Return only the flat, bounded MT5 display contracts.

    Full analytical bundles stay in the isolated output/shadow directories;
    the live terminal receives only files consumed by the sidepath indicator.
    """
    return [
        output_dir / f"{stub}_{level}.json"
        for level in ("L0", "L1", "L2", "L3", "L4")
    ] + [
        output_dir / f"{stub}_{level}_centers.json"
        for level in ("L0", "L1", "L2", "L3", "L4")
    ] + [
        output_dir / f"{stub}_mt5_display.json",
        # Commit marker must be copied last. The MT5 reader refuses to draw
        # until every level revision matches this generation.
        output_dir / f"{stub}_generation.json",
    ]


def _publish_mt5_files(output_dir: Path, stub: str, destination_dir: Path | None) -> dict[str, str]:
    if destination_dir is None:
        return {}
    published: dict[str, str] = {}
    for source in _mt5_publish_sources(output_dir, stub):
        if not source.is_file():
            raise FileNotFoundError(f"missing sidepath MT5 publish source: {source}")
        destination = Path(destination_dir) / source.name
        _atomic_copy(source, destination)
        published[source.name] = str(destination)
    return published


def _write_and_commit_delivery(
    bundle: Mapping[str, Any],
    *,
    output_dir: Path,
    stub: str,
    write_full: bool = True,
) -> dict[str, str]:
    """Prepare the complete generation first, then commit its manifest last."""
    staging = output_dir / f".{stub}.generation.{os.getpid()}"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        if write_full:
            # Keep the historical callable shape for isolated/batch test
            # adapters that provide the original three-keyword API.
            staged_paths = write_l0_to_l4_delivery(
                bundle,
                output_dir=staging,
                stub=stub,
            )
        else:
            staged_paths = write_l0_to_l4_delivery(
                bundle,
                output_dir=staging,
                stub=stub,
                write_full=False,
            )
        committed: dict[str, str] = {}
        ordered_keys = [key for key in staged_paths if key != "manifest"] + ["manifest"]
        for key in ordered_keys:
            source = Path(staged_paths[key])
            destination = output_dir / source.name
            _atomic_copy(source, destination)
            committed[key] = str(destination)
        return committed
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _archive_previous_outputs(output_dir: Path, stub: str, manifest: Mapping[str, Any], *, history_limit: int) -> str:
    if not manifest or int(history_limit) <= 0:
        return ""
    revision = str(manifest.get("revision") or "unknown").replace("sha256:", "")[:12]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_dir = output_dir / "history" / f"{stamp}_{revision}"
    candidates = [
        output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json",
        output_dir / f"{stub}_L0_to_L4_sidepath_progress.json",
        output_dir / f"{stub}_L0_to_L4_sidepath_anomalies.json",
    ]
    copied = False
    for source in candidates:
        if source.is_file():
            archive_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, archive_dir / source.name)
            copied = True
    history_root = output_dir / "history"
    if history_root.is_dir():
        archives = sorted((row for row in history_root.iterdir() if row.is_dir()), key=lambda row: row.name, reverse=True)
        for old in archives[int(history_limit) :]:
            shutil.rmtree(old)
    return str(archive_dir) if copied else ""


def _run_l0_to_l4_sidepath_job_unlocked(
    segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    stub: str,
    output_dir: Path,
    mt5_shadow_dir: Path | None = None,
    mt5_publish_dir: Path | None = None,
    force: bool = False,
    stale_lock_seconds: int = 3600,
    history_limit: int = 10,
    authoritative: bool = False,
) -> dict[str, Any]:
    """Run one recoverable side-path job without touching main-flow files.

    ``authoritative=True`` uses the shared recursive outcome, including a
    dependency-closed append update and compact persisted state.  The default
    retains the historical batch contract for callers that only request an
    isolated audit generation.
    """
    output_dir = Path(output_dir)
    rows = _input_rows(segments)
    input_revision = _revision(rows)
    algorithm_revision = sidepath_algorithm_revision()
    manifest_path = output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json"
    progress_path = output_dir / f"{stub}_L0_to_L4_sidepath_progress.json"
    error_path = output_dir / f"{stub}_L0_to_L4_sidepath_error.json"
    state_path = output_dir / f"{stub}_L0_to_L4_sidepath_state.json"
    lock_path = output_dir / f".{stub}_L0_to_L4_sidepath.lock"
    output_dir.mkdir(parents=True, exist_ok=True)

    previous_manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            previous_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous_manifest = {}
    cache_validator = (
        _cached_incremental_outputs_are_valid
        if authoritative and state_path.is_file()
        else _cached_outputs_are_valid
    )
    cache_valid = (
        not force
        and previous_manifest.get("input_revision") == input_revision
        and previous_manifest.get("algorithm_revision") == algorithm_revision
        and bool((previous_manifest.get("contract_validation") or {}).get("passed"))
        and cache_validator(output_dir, stub)
    )
    if authoritative and state_path.is_file():
        try:
            cached_state = json.loads(state_path.read_text(encoding="utf-8"))
            cache_valid = cache_valid and bool(
                validate_same_level_state(
                    cached_state,
                    rows,
                    symbol=symbol,
                    base_level=base_level,
                    algorithm_revision=algorithm_revision,
                ).get("valid")
            )
            cache_valid = cache_valid and (
                str(cached_state.get("current_manifest_revision") or "")
                == str(previous_manifest.get("revision") or "")
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            cache_valid = False
    if cache_valid:
        progress = {
            "schema_version": "same_level_sidepath_progress_v1",
            "status": "cache_hit",
            "symbol": symbol,
            "base_level": base_level,
            "input_segment_count": len(rows),
            "input_revision": input_revision,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "state_path": str(state_path) if authoritative else "",
        }
        _atomic_json(progress_path, progress)
        current_bundle = _load_current_sidepath_bundle(output_dir, stub)
        published_paths = _publish_mt5_files(output_dir, stub, mt5_publish_dir)
        return {
            "status": "cache_hit",
            "manifest": previous_manifest,
            "bundle": current_bundle,
            "current_bundle_source": "current_sidepath_outputs",
            "update_mode": "cache_hit",
            "requires_full_audit": bool(previous_manifest.get("requires_full_audit", False)),
            "mt5_published_paths": published_paths,
            "progress_path": str(progress_path),
        }

    # Re-check the cache after taking the lock.  A concurrent writer may have
    # published a valid generation between the optimistic probe above and the
    # lock acquisition; returning the earlier decision would be a TOCTOU
    # race and could overwrite that generation unnecessarily.
    try:
        loaded_locked_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        locked_manifest = loaded_locked_manifest if isinstance(loaded_locked_manifest, dict) else {}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        locked_manifest = {}
    locked_state: dict[str, Any] | None = None
    if authoritative and state_path.is_file():
        try:
            loaded_locked_state = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded_locked_state, dict):
                locked_state = loaded_locked_state
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            locked_state = None
    locked_cache_valid = bool(
        not force
        and locked_manifest.get("input_revision") == input_revision
        and locked_manifest.get("algorithm_revision") == algorithm_revision
        and bool((locked_manifest.get("contract_validation") or {}).get("passed"))
        and cache_validator(output_dir, stub)
    )
    if authoritative:
        locked_cache_valid = bool(
            locked_cache_valid
            and locked_state is not None
            and validate_same_level_state(
                locked_state,
                rows,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            ).get("valid")
            and str(locked_state.get("current_manifest_revision") or "")
            == str(locked_manifest.get("revision") or "")
        )
    if locked_cache_valid:
        progress = {
            "schema_version": "same_level_sidepath_progress_v1",
            "status": "cache_hit",
            "symbol": symbol,
            "base_level": base_level,
            "input_segment_count": len(rows),
            "input_revision": input_revision,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "state_path": str(state_path) if authoritative else "",
            "cache_lock_recheck": True,
        }
        _atomic_json(progress_path, progress)
        current_bundle = _load_current_sidepath_bundle(output_dir, stub)
        published_paths = _publish_mt5_files(output_dir, stub, mt5_publish_dir)
        return {
            "status": "cache_hit",
            "manifest": locked_manifest,
            "bundle": current_bundle,
            "current_bundle_source": "current_sidepath_outputs",
            "update_mode": "cache_hit",
            "requires_full_audit": bool(locked_manifest.get("requires_full_audit", False)),
            "mt5_published_paths": published_paths,
            "progress_path": str(progress_path),
        }
    # Continue from the generation observed under the lock rather than the
    # stale optimistic manifest used for the first probe.
    previous_manifest = locked_manifest

    started = time.perf_counter()
    previous_count = int(previous_manifest.get("input_segment_count") or 0)
    previous_revision = str(previous_manifest.get("input_revision") or "")
    append_only = bool(
        previous_count > 0
        and len(rows) >= previous_count
        and _revision(rows[:previous_count]) == previous_revision
    )
    update_mode = "forced_full_recompute" if force else (
        "append_detected_full_recompute" if append_only else "full_recompute"
    )
    _atomic_json(
        progress_path,
        {
            "schema_version": "same_level_sidepath_progress_v1",
            "status": "running",
            "stage": "recursive_analysis",
            "symbol": symbol,
            "base_level": base_level,
            "input_segment_count": len(rows),
            "input_revision": input_revision,
            "update_mode": update_mode,
            "started_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    try:
        previous_state: dict[str, Any] | None = None
        if authoritative and state_path.is_file():
            try:
                loaded_state = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(loaded_state, dict):
                    previous_state = loaded_state
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                previous_state = None
        if authoritative:
            outcome = build_authoritative_l0_to_l4_outcome(
                rows,
                symbol=symbol,
                base_level=base_level,
                previous_state=previous_state,
                force_full=force,
            )
            bundle = dict(outcome["bundle"])
            update_mode = str(outcome.get("update_mode") or update_mode)
            requires_full_audit = bool(outcome.get("requires_full_audit"))
            diagnostics = dict(outcome.get("diagnostics") or {})
            next_state = dict(outcome.get("next_state") or {})
        else:
            outcome = None
            bundle = build_l0_to_l4_delivery(rows, symbol=symbol, base_level=base_level)
            requires_full_audit = True
            diagnostics = {}
            next_state = {}
        contract_validation = validate_l0_to_l4_sidepath_bundle(bundle)
        bundle["contract_validation"] = contract_validation
        if not contract_validation["passed"]:
            raise RuntimeError(
                "sidepath contract validation failed: "
                + "; ".join(contract_validation["errors"][:10])
            )
        elapsed = time.perf_counter() - started
        runtime = {
            "input_segment_count": len(rows),
            "input_revision": input_revision,
            "update_mode": update_mode,
            "append_only_detected": append_only,
            "elapsed_seconds": round(elapsed, 3),
        }
        bundle["runtime"] = runtime
        manifest = dict(bundle["manifest"])
        manifest.update(runtime)
        manifest["contract_validation"] = contract_validation
        manifest["update_mode"] = update_mode
        manifest["requires_full_audit"] = requires_full_audit
        manifest["authoritative"] = bool(authoritative)
        manifest["baseline_not_current"] = bool(authoritative and not requires_full_audit)
        if authoritative:
            manifest["state_revision"] = str(next_state.get("revision") or "")
        manifest["audit_lifecycle"] = audit_lifecycle_metadata(
            update_mode=update_mode,
            requires_full_audit=requires_full_audit,
            current_input_revision=input_revision,
            state_revision=str(next_state.get("revision") or "") if authoritative else "",
            baseline_manifest_revision=(
                _baseline_manifest_revision(previous_manifest)
                if authoritative and not requires_full_audit
                else ""
            ),
        )
        if diagnostics:
            manifest["incremental_diagnostics"] = diagnostics
        manifest["revision"] = _manifest_revision(
            {key: value for key, value in manifest.items() if key != "revision"}
        )
        bundle["manifest"] = manifest
        generation = dict(bundle.get("mt5_generation") or {})
        generation["manifest_revision"] = manifest["revision"]
        generation["revision"] = _revision(
            {key: value for key, value in generation.items() if key != "revision"}
        )
        bundle["mt5_generation"] = generation
        if authoritative:
            # Publication binding is an ephemeral commit marker excluded from
            # the compact classifier revision.  It lets a stable cache-hit
            # prove that current per-level outputs and state refer to the same
            # manifest without reopening the historical full audit.
            next_state["current_manifest_revision"] = str(manifest["revision"])
        history_archive = ""
        if previous_manifest and (
            previous_manifest.get("input_revision") != input_revision
            or previous_manifest.get("algorithm_revision") != algorithm_revision
        ):
            history_archive = _archive_previous_outputs(
                output_dir,
                stub,
                previous_manifest,
                history_limit=int(history_limit),
            )
        paths = _write_and_commit_delivery(
            bundle,
            output_dir=output_dir,
            stub=stub,
            write_full=bool(requires_full_audit or not authoritative),
        )

        shadow_paths: dict[str, str] = {}
        if mt5_shadow_dir is not None:
            mt5_shadow_dir = Path(mt5_shadow_dir)
            for key, value in paths.items():
                if key == "full":
                    continue
                source = Path(value)
                destination = mt5_shadow_dir / source.name
                _atomic_copy(source, destination)
                shadow_paths[key] = str(destination)
        published_paths = _publish_mt5_files(output_dir, stub, mt5_publish_dir)
        # State is the commit record for the next incremental cycle.  It is
        # advanced only after local generation and the live MT5 publication
        # both succeed; a publish failure therefore preserves the prior state.
        if authoritative:
            _atomic_json(state_path, next_state)
        if error_path.exists():
            error_path.unlink()
        progress = {
            "schema_version": "same_level_sidepath_progress_v1",
            "status": "complete",
            "stage": "done",
            "symbol": symbol,
            "base_level": base_level,
            **runtime,
            "quality_gate": manifest.get("quality_gate") or {},
            "paths": paths,
            "state_path": str(state_path) if authoritative else "",
            "mt5_shadow_paths": shadow_paths,
            "mt5_published_paths": published_paths,
            "history_archive": history_archive,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_json(progress_path, progress)
        return {
            "status": "complete",
            "manifest": manifest,
            "paths": paths,
            "bundle": bundle,
            "update_mode": update_mode,
            "requires_full_audit": requires_full_audit,
            "state_path": str(state_path) if authoritative else "",
            "mt5_shadow_paths": shadow_paths,
            "mt5_published_paths": published_paths,
            "history_archive": history_archive,
            "progress_path": str(progress_path),
        }
    except Exception as exc:
        error = {
            "schema_version": "same_level_sidepath_error_v1",
            "status": "error",
            "symbol": symbol,
            "base_level": base_level,
            "input_segment_count": len(rows),
            "input_revision": input_revision,
            "update_mode": update_mode,
            "reason": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "previous_valid_manifest_preserved": manifest_path.is_file(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_json(error_path, error)
        _atomic_json(progress_path, {**error, "schema_version": "same_level_sidepath_progress_v1"})
        raise
    finally:
        # The public wrapper owns the lock.  Keeping this function explicitly
        # unlocked makes it impossible to accidentally read a manifest or
        # publish an MT5 cache before the caller's lock scope.
        pass


def run_l0_to_l4_sidepath_job(
    segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    stub: str,
    output_dir: Path,
    mt5_shadow_dir: Path | None = None,
    mt5_publish_dir: Path | None = None,
    force: bool = False,
    stale_lock_seconds: int = 3600,
    history_limit: int = 10,
    authoritative: bool = False,
) -> dict[str, Any]:
    """Acquire the per-stub lock before any manifest/cache/state read."""

    resolved_output_dir = Path(output_dir)
    resolved_output_dir.mkdir(parents=True, exist_ok=True)
    lock_path = resolved_output_dir / f".{stub}_L0_to_L4_sidepath.lock"
    owner_token = _acquire_lock(lock_path, stale_lock_seconds=int(stale_lock_seconds))
    primary_error: BaseException | None = None
    try:
        return _run_l0_to_l4_sidepath_job_unlocked(
            segments,
            symbol=symbol,
            base_level=base_level,
            stub=stub,
            output_dir=resolved_output_dir,
            mt5_shadow_dir=mt5_shadow_dir,
            mt5_publish_dir=mt5_publish_dir,
            force=force,
            stale_lock_seconds=stale_lock_seconds,
            history_limit=history_limit,
            authoritative=authoritative,
        )
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            _release_lock(lock_path, owner_token)
        except BaseException as release_error:
            if primary_error is not None:
                try:
                    primary_error.add_note(f"sidepath job lock release failed: {release_error}")
                except Exception:
                    pass
            else:
                raise


__all__ = ["run_l0_to_l4_sidepath_job"]
