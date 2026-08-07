from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Fail-closed repair workflow for invalid CN A-share kline caches.

The command is deliberately separate from the daily scanner.  It selects only
``invalid_kline`` symbols from an explicitly failed source run, fetches a full
replacement into staging, validates the replacement, and then swaps files by
rename.  Existing cache files are quarantined rather than edited in place.
No network or repair action occurs unless ``--apply`` is explicitly supplied.
"""


import argparse
import hashlib
import json
import math
import os
import re
import shutil
import stat
import sys
import time as time_module
import uuid
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))
from _paths import REPO_ROOT, add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.production_runtime import RunLock, iso_now  # noqa: E402
from a_share_scanner.production_runtime import CalendarDataError, TradingCalendar  # noqa: E402
from chan_recursive_engine.a_share.kline_cache import (  # noqa: E402
    KlineValidationError,
    cache_path_for_symbol,
    decode_cache_payload_bytes,
    fetch_symbol_klines,
    load_cached_klines,
    parse_datetime,
    validate_kline_rows,
    write_cached_klines,
)
from chan_recursive_engine.a_share.universe import normalize_cn_symbol  # noqa: E402
from chan_recursive_engine.io.data_sources import (  # noqa: E402
    TDX_CN_ZERO_SENTINEL,
    is_tdx_cn_zero_sentinel,
    parse_decimal_exact,
)


REPAIR_SCHEMA_VERSION = "a_share_kline_cache_repair_v1"
REPAIR_JOURNAL_SCHEMA_VERSION = "a_share_kline_cache_repair_journal_v2"
REPAIR_PLAN_SCHEMA_VERSION = "a_share_kline_cache_repair_plan_v4"
CANARY_RECEIPT_SCHEMA_VERSION = "a_share_kline_canary_receipt_v4"
CANONICAL_ARCHIVE_SCHEMA_VERSION = "a_share_kline_repair_archive_v1"
REPAIR_THREAT_MODEL = {
    "trusted_boundary": "local_account_acl",
    "controls": "lexical_canonical_roots_reparse_identity_sha_checks",
    "not_protected_against": "malicious_same_account_or_administrator_race",
}
REPAIR_POLICY = "preserve_authorized_overlap_v1"
REPAIR_POLICY_REVISION = "preserve_authorized_overlap_v2"
REPAIR_CANDIDATE_MERGE_REVISION = "offline_sentinel_only_v1"
PRODUCTION_MANIFEST_SCHEMA = "a_share_production_run_manifest_v3"
BLOCKED_DIAGNOSTICS_SCHEMA = "a_share_daily_blocked_scan_v1"
EXPECTED_UNIVERSE_COUNT = 5018
EXPECTED_SUCCESS_COUNT = 4635
EXPECTED_FAILURE_COUNT = 383
EXPECTED_INVALID_KLINE_COUNT = 381
EXPECTED_OTHER_FAILURE_COUNT = 2
DEFAULT_EXPECTED_COUNT = 381
DEFAULT_LEGACY_SENTINEL_COUNT = 373
DEFAULT_CLEAN_PRIOR_TOPUP_COUNT = 8
PRODUCTION_MIN_ROWS = 800
LEGACY_13_00_TIME = time(13, 0)
DEFAULT_STATE_ROOT = REPO_ROOT / "var" / "a_share" / "state"
# The legacy daily recommendation still reads the delivery-layer cache.  The
# repair CLI is deliberately stricter: production repair artifacts live in
# their own repository-owned roots so an operator cannot point an apply at an
# arbitrary checkout, temporary directory, or re-signed copy of a plan.
CLI_CANONICAL_CACHE_ROOT = REPO_ROOT / "var" / "a_share" / "cache"
CLI_CANONICAL_STATE_ROOT = REPO_ROOT / "var" / "a_share" / "state"
CLI_CANONICAL_STAGING_ROOT = REPO_ROOT / "var" / "a_share" / "repair_staging"
CLI_CANONICAL_QUARANTINE_ROOT = REPO_ROOT / "var" / "a_share" / "repair_quarantine"
CLI_CANONICAL_MANIFEST = REPO_ROOT / "var" / "ops" / "a_share_kline_repair.json"
CLI_CANONICAL_JOURNAL = CLI_CANONICAL_STATE_ROOT / "a_share_kline_repair.journal.json"
CLI_CANONICAL_LOCK = CLI_CANONICAL_STATE_ROOT / "a_share_daily_scan.lock"
DEFAULT_CALENDAR = REPO_ROOT / "rust_core" / "config" / "a_share_trading_calendar_2026.json"
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _canonical_plan_path() -> Path:
    """Return the immutable plan artifact path derived from the apply manifest."""

    manifest = CLI_CANONICAL_MANIFEST.resolve()
    return manifest.with_name(f"{manifest.stem}.plan.json")


def _canonical_canary_receipt_path() -> Path:
    """Return the immutable canary receipt path derived from the apply manifest."""

    manifest = CLI_CANONICAL_MANIFEST.resolve()
    return manifest.with_name(f"{manifest.stem}.canary.receipt.json")


def _canonical_canary_audit_path() -> Path:
    """Return the independent canary audit path (success receipt is separate)."""

    manifest = CLI_CANONICAL_MANIFEST.resolve()
    return manifest.with_name(f"{manifest.stem}.canary.audit.json")


def _canonical_apply_audit_path() -> Path:
    """Return the immutable apply audit path under the canonical state root."""

    journal = CLI_CANONICAL_JOURNAL.resolve()
    return journal.with_name("a_share_kline_repair.apply.audit.json")


def _apply_audit_path(plan: Mapping[str, Any]) -> Path:
    path_fn = _lexical_path if bool(plan.get("strict_source")) else _resolve_path
    explicit = str(plan.get("audit_path") or "").strip()
    if explicit:
        return path_fn(explicit)
    roots = plan.get("roots") if isinstance(plan.get("roots"), Mapping) else {}
    journal = path_fn(str(roots.get("journal_path") or CLI_CANONICAL_JOURNAL))
    return journal.with_name("a_share_kline_repair.apply.audit.json")


CLI_CANONICAL_PLAN = _canonical_plan_path()
CLI_CANONICAL_CANARY_RECEIPT = _canonical_canary_receipt_path()
CLI_CANONICAL_CANARY_AUDIT = _canonical_canary_audit_path()
CLI_CANONICAL_APPLY_AUDIT = _canonical_apply_audit_path()


class RepairError(RuntimeError):
    """A deterministic repair safety barrier."""


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _file_identity(path: str | Path) -> tuple[int, int, int, int]:
    """Return a stable lstat identity used for read/move TOCTOU checks."""

    info = os.lstat(str(path))
    return (
        int(getattr(info, "st_dev", 0) or 0),
        int(getattr(info, "st_ino", 0) or 0),
        int(getattr(info, "st_size", 0) or 0),
        int(getattr(info, "st_mtime_ns", 0) or 0),
    )


def _read_bytes_verified(path: str | Path, *, label: str | None = None) -> bytes:
    """Read one file only when its lexical identity is stable across the read."""

    target = _validate_no_reparse_components(path, label=label or f"file:{path}")
    before = _file_identity(target)
    raw = target.read_bytes()
    _validate_no_reparse_components(target, label=label or f"file:{path}")
    after = _file_identity(target)
    if before != after:
        raise RepairError(f"file identity changed while reading: {target}")
    return raw


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(_read_bytes_verified(path, label=f"SHA file:{path}"))


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant: {value}")


def _load_json(path: Path) -> Any:
    try:
        return json.loads(
            _read_bytes_verified(path, label=f"JSON file:{path}").decode("utf-8-sig"),
            parse_constant=_reject_json_constant,
        )
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RepairError(f"cannot read JSON: {path}: {exc}") from exc


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fsync_parent(path: Path) -> None:
    try:
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(directory_fd)
    except OSError:
        pass
    finally:
        os.close(directory_fd)


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path = _validate_no_reparse_components(path, label=f"atomic JSON:{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    _validate_no_reparse_components(temporary, label=f"atomic JSON temporary:{temporary}")
    try:
        temporary.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2),
            encoding="utf-8",
            newline="\n",
        )
        with temporary.open("r+b") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        replace_retry = 0
        while True:
            try:
                _safe_replace(temporary, path, destination_root=path.parent, label=f"atomic JSON:{path.name}")
                break
            except PermissionError as exc:
                error_code = getattr(exc, "winerror", None)
                if error_code is None:
                    error_code = getattr(exc, "errno", None)
                if (
                    error_code not in {5, 32}
                    or replace_retry >= 10
                    or not os.path.lexists(str(temporary))
                ):
                    raise
                time_module.sleep(min(0.01 * (2**replace_retry), 0.5))
                replace_retry += 1
        _fsync_parent(path)
    finally:
        try:
            _safe_unlink(temporary, label=f"atomic JSON temporary cleanup:{temporary.name}")
        except OSError:
            pass


def _resolve_path(value: str | Path, *, base: Path | None = None) -> Path:
    path = Path(value)
    if not path.is_absolute() and base is not None:
        path = base / path
    return path.expanduser().resolve()


def _lexical_path(value: str | Path, *, base: Path | None = None) -> Path:
    """Normalize a path without resolving symlinks/reparse points."""

    path = Path(value)
    if not path.is_absolute() and base is not None:
        path = base / path
    if not path.is_absolute():
        path = Path.cwd() / path
    return Path(os.path.normpath(str(path)))


def _is_reparse_point(path: Path) -> bool:
    try:
        info = os.lstat(str(path))
    except (FileNotFoundError, OSError):
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400) or 0x400)
    return bool(attributes & reparse_flag)


def _validate_no_reparse_components(path: str | Path, *, label: str) -> Path:
    """Reject symlink/junction/reparse components before any filesystem write."""

    lexical = _lexical_path(path)
    current = Path(lexical.anchor) if lexical.anchor else Path()
    parts = lexical.parts[1:] if lexical.anchor else lexical.parts
    for part in parts:
        current = current / part
        if os.path.lexists(str(current)) and _is_reparse_point(current):
            raise RepairError(f"{label} contains symlink/junction/reparse component: {current}")
    return lexical


def _validate_lexical_containment(child: str | Path, parent: str | Path, *, label: str) -> None:
    child_path = _lexical_path(child)
    parent_path = _lexical_path(parent)
    if child_path != parent_path and parent_path not in child_path.parents:
        raise RepairError(f"{label} escapes lexical parent: {child_path}")


def _safe_replace(
    source: str | Path,
    destination: str | Path,
    *,
    expected_sha: str | None = None,
    destination_root: str | Path | None = None,
    label: str = "transaction move",
) -> None:
    """Recheck lexical/reparse state and source identity immediately before move.

    Windows does not expose a universally portable no-follow rename API from
    Python.  The identity/hash checks narrow the race window and fail closed if
    a local process swaps the source between validation and ``os.replace``.
    """

    source_path = _validate_no_reparse_components(source, label=f"{label} source")
    destination_path = _validate_no_reparse_components(destination, label=f"{label} destination")
    if destination_root is not None:
        destination_root_path = _validate_no_reparse_components(destination_root, label=f"{label} destination root")
        _validate_lexical_containment(destination_path, destination_root_path, label=f"{label} destination")
    before_identity = _file_identity(source_path)
    before_sha = _sha256_file(source_path)
    if expected_sha not in (None, "") and before_sha != str(expected_sha).lower():
        raise RepairError(f"{label} source SHA drift: {source_path}")
    destination_exists = os.path.lexists(str(destination_path))
    destination_identity = _file_identity(destination_path) if destination_exists else None
    # Recheck the lexical source and destination one final time immediately
    # before handing paths to the platform rename primitive.  Repeat both the
    # identity and digest check: a local process can replace a regular file
    # without introducing a reparse point, so a path-only check is not enough.
    _validate_no_reparse_components(source_path, label=f"{label} source")
    _validate_no_reparse_components(destination_path, label=f"{label} destination")
    latest_identity = _file_identity(source_path)
    latest_sha = _sha256_file(source_path)
    if latest_identity != before_identity or latest_sha != before_sha:
        raise RepairError(f"{label} source changed before move: {source_path}")
    if destination_exists:
        if not os.path.lexists(str(destination_path)) or _file_identity(destination_path) != destination_identity:
            raise RepairError(f"{label} destination changed before move: {destination_path}")
    elif os.path.lexists(str(destination_path)):
        raise RepairError(f"{label} destination appeared before move: {destination_path}")
    os.replace(source_path, destination_path)
    _validate_no_reparse_components(destination_path, label=f"{label} destination")
    after_identity = _file_identity(destination_path)
    if after_identity != before_identity:
        raise RepairError(f"{label} file identity changed during move: {destination_path}")
    after_sha = _sha256_file(destination_path)
    if after_sha != before_sha:
        raise RepairError(f"{label} destination SHA mismatch: {destination_path}")


def _safe_unlink(path: str | Path, *, expected_sha: str | None = None, label: str = "transaction unlink") -> None:
    """Unlink only a stable non-reparse file with an optional expected SHA."""

    target = _validate_no_reparse_components(path, label=f"{label} target")
    if not os.path.lexists(str(target)):
        return
    before_identity = _file_identity(target)
    before_sha = _sha256_file(target)
    if expected_sha not in (None, "") and before_sha != str(expected_sha).lower():
        raise RepairError(f"{label} target SHA drift: {target}")
    _validate_no_reparse_components(target, label=f"{label} target")
    latest_identity = _file_identity(target)
    latest_sha = _sha256_file(target)
    if latest_identity != before_identity or latest_sha != before_sha:
        raise RepairError(f"{label} target changed before unlink: {target}")
    target.unlink()
    if os.path.lexists(str(target)):
        raise RepairError(f"{label} target still exists after unlink: {target}")


def _validate_non_overlapping_paths(paths: Mapping[str, str | Path]) -> dict[str, Path]:
    resolved = {name: _resolve_path(value) for name, value in paths.items()}
    names = list(resolved)
    for index, left_name in enumerate(names):
        left = resolved[left_name]
        for right_name in names[index + 1 :]:
            right = resolved[right_name]
            if left == right or left in right.parents or right in left.parents:
                raise RepairError(
                    f"repair paths overlap: {left_name}={left}; {right_name}={right}"
                )
    return resolved


def _plan_digest(plan: Mapping[str, Any]) -> str:
    body = {key: value for key, value in plan.items() if key != "plan_digest"}
    return _sha256_bytes(_canonical_json(body).encode("utf-8"))


def _validate_plan_digest(plan: Mapping[str, Any]) -> None:
    declared = str(plan.get("plan_digest") or "").strip()
    if not declared or declared != _plan_digest(plan):
        raise RepairError("repair plan digest mismatch")


def _source_authorization_digest(authorization: Mapping[str, Any]) -> str:
    """Hash only the bound authorization fields, excluding loaded payloads."""

    body = {
        key: value
        for key, value in authorization.items()
        if key not in {"manifest", "rows", "source_authorization_digest"}
    }
    return _sha256_bytes(_canonical_json(body).encode("utf-8"))


def _source_paths(source_run: str | Path) -> tuple[Path | None, Path]:
    root = Path(source_run).resolve()
    if root.is_file():
        if root.name == "manifest.json":
            manifest = root
            candidates = [root.parent / "scan_results.json", root.parent / "child" / "scan_results.json"]
        elif root.name in {"scan_results.json", "scan_results_v1.json"}:
            manifest = root.parent / "manifest.json"
            candidates = [root]
        else:
            manifest = root.parent / "manifest.json"
            candidates = [root]
    elif root.is_dir():
        manifest = root / "manifest.json"
        candidates = [root / "scan_results.json", root / "child" / "scan_results.json"]
        candidates.extend(sorted(root.rglob("scan_results.json")))
    else:
        raise RepairError(f"source failed run does not exist: {root}")
    result_path = next((path for path in candidates if path.is_file()), None)
    if result_path is None and manifest.is_file():
        try:
            manifest_payload = _load_json(manifest)
            if isinstance(manifest_payload, Mapping):
                for key in ("scan_results", "results", "child_manifest"):
                    value = manifest_payload.get(key)
                    if isinstance(value, Mapping):
                        value = value.get("path") or value.get("file")
                    if isinstance(value, str):
                        candidate = Path(value)
                        if not candidate.is_absolute():
                            candidate = manifest.parent / candidate
                        candidate = candidate.resolve()
                        if manifest.parent.resolve() not in candidate.parents:
                            raise RepairError(f"source results escapes run directory: {candidate}")
                        if candidate.is_file() and candidate.name.endswith(".json"):
                            if candidate.name == "child_manifest.json":
                                child_path = candidate
                                child = _load_json(child_path)
                                if isinstance(child, Mapping):
                                    nested = child.get("files")
                                    if isinstance(nested, Mapping):
                                        value = nested.get("results")
                                        candidate = Path(str(value or ""))
                                        if not candidate.is_absolute():
                                            candidate = child_path.parent / candidate
                                        candidate = candidate.resolve()
                                        if manifest.parent.resolve() not in candidate.parents:
                                            raise RepairError(f"source results escapes run directory: {candidate}")
                            if candidate.is_file():
                                result_path = candidate
                                break
        except RepairError:
            raise
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass
    if result_path is None:
        # Coverage-gated production children persist their complete result
        # rows inside blocked_scan_diagnostics.json before exiting non-zero;
        # that immutable artifact is a valid result authority when a separate
        # scan_results.json was never emitted.
        embedded_root = manifest.parent if manifest.is_file() else root
        embedded = embedded_root / "blocked_scan_diagnostics.json"
        if embedded.is_file():
            result_path = embedded
    if result_path is None:
        raise RepairError(f"source failed run has no scan_results.json: {root}")
    return (manifest if manifest.is_file() else None), result_path


def _result_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [dict(item) for item in payload if isinstance(item, Mapping)]
    if isinstance(payload, Mapping):
        for key in ("results", "scan_results", "symbols", "items"):
            nested = payload.get(key)
            if isinstance(nested, list):
                return [dict(item) for item in nested if isinstance(item, Mapping)]
    raise RepairError("source scan_results.json must contain a result list")


def _source_failed_status(manifest_path: Path | None) -> str:
    if manifest_path is None:
        raise RepairError("source failed run manifest is required")
    payload = _load_json(manifest_path)
    status = str(payload.get("status") or "").upper() if isinstance(payload, Mapping) else ""
    if status not in {"FAILED", "FAILED_PREFLIGHT", "FAILED_COVERAGE"}:
        raise RepairError(f"source run is not failed: status={status or 'missing'}")
    return status


def _artifact_ref(
    manifest: Mapping[str, Any],
    *,
    keys: Sequence[str],
    run_root: Path,
) -> Path:
    path, _ = _artifact_ref_info(manifest, keys=keys, run_root=run_root)
    return path


def _artifact_ref_info(
    manifest: Mapping[str, Any],
    *,
    keys: Sequence[str],
    run_root: Path,
) -> tuple[Path, str | None]:
    files = manifest.get("files")
    candidates: list[Any] = [manifest.get(key) for key in keys]
    if isinstance(files, Mapping):
        candidates.extend(files.get(key) for key in keys)
    artifacts = manifest.get("artifacts")
    if isinstance(artifacts, Mapping):
        candidates.extend(artifacts.get(key) for key in keys)
    terminal_artifacts = manifest.get("terminal_artifacts")
    if isinstance(terminal_artifacts, Mapping):
        candidates.extend(terminal_artifacts.get(key) for key in keys)
    for value in candidates:
        declared_sha: str | None = None
        if isinstance(value, Mapping):
            declared_sha = str(value.get("sha256") or value.get("sha") or "").strip().lower() or None
            value = value.get("path") or value.get("file")
        if isinstance(value, str) and value.strip():
            path = _resolve_path(value, base=run_root)
            if run_root not in path.parents:
                raise RepairError(f"source artifact escapes run directory: {path}")
            if path.is_file():
                if declared_sha is not None and (
                    len(declared_sha) != 64 or declared_sha != _sha256_file(path)
                ):
                    raise RepairError(f"source artifact SHA mismatch: {path}")
                return path, declared_sha
    defaults = {
        "child_error.json": {"child_error", "child_error_path"},
        "blocked_scan_diagnostics.json": {"blocked_scan_diagnostics", "blocked_diagnostics", "blocked_scan"},
    }
    for filename, aliases in defaults.items():
        path = run_root / filename
        if path.is_file() and aliases.intersection(keys):
            return path, None
    raise RepairError(f"source terminal artifact missing: {', '.join(keys)}")


def _artifact_sha(path: Path) -> str:
    if not path.is_file():
        raise RepairError(f"source artifact missing: {path}")
    return _sha256_file(path)


def _mapping_counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    successes = sum(1 for row in rows if row.get("ok") is True)
    failures = sum(1 for row in rows if row.get("ok") is False)
    invalid = sum(1 for row in rows if str(row.get("failure_code") or "").strip().lower() == "invalid_kline")
    other = failures - invalid
    return {
        "universe_count": len(rows),
        "success_count": successes,
        "failure_count": failures,
        "invalid_kline_count": invalid,
        "other_failure_count": other,
    }


def _severe_failure_count(rows: Sequence[Mapping[str, Any]]) -> int:
    """Count the explicit severe diagnostics carried by scanner rows.

    ``severe`` is intentionally not inferred from a free-form reason string:
    the terminal source contract must bind the structured flag emitted by the
    scanner.  A truthy boolean is accepted for compatibility with JSON
    producers that serialize the flag as ``1``/``true``.
    """

    count = 0
    for row in rows:
        explicit = row.get("severe") is True or row.get("severe") == 1
        reason = str(row.get("reason") or "").strip().lower()
        # The 2026-08-03 scanner emitted the severe quality-gate marker in
        # ``reason`` rather than a top-level boolean.  Restrict the fallback
        # to deterministic failed rows so ordinary explanatory text cannot
        # inflate the terminal count.
        reason_marker = row.get("ok") is False and str(row.get("failure_class") or "").lower() == "deterministic" and "severe" in reason
        if explicit or reason_marker:
            count += 1
    return count


def _inventory_from_manifest(manifest: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str]:
    preflight = manifest.get("preflight")
    if not isinstance(preflight, Mapping):
        preflight = manifest.get("cache_preflight")
    inventory = preflight.get("self_inventory") if isinstance(preflight, Mapping) else None
    if not isinstance(inventory, Mapping):
        raise RepairError("source preflight self_inventory is missing")
    files = inventory.get("files")
    if not isinstance(files, list):
        raise RepairError("source preflight inventory files are missing")
    normalized: list[dict[str, Any]] = []
    for item in files:
        if not isinstance(item, Mapping):
            raise RepairError("source preflight inventory entry is malformed")
        name = str(item.get("path") or item.get("file") or "").strip()
        sha = str(item.get("sha256") or "").strip().lower()
        if not name or len(sha) != 64:
            raise RepairError("source preflight inventory entry lacks SHA")
        try:
            int(sha, 16)
        except ValueError as exc:
            raise RepairError("source preflight inventory SHA is not hexadecimal") from exc
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError) as exc:
            raise RepairError("source preflight inventory size is invalid") from exc
        if size < 0:
            raise RepairError("source preflight inventory size is negative")
        normalized.append({"path": name, "size": size, "sha256": sha})
    declared_order_digest = _sha256_bytes(_canonical_json(normalized).encode("utf-8"))
    normalized.sort(key=lambda item: str(item["path"]))
    sorted_digest = _sha256_bytes(_canonical_json(normalized).encode("utf-8"))
    declared = ""
    if isinstance(inventory, Mapping):
        declared = str(inventory.get("digest") or "").strip()
    if not declared and isinstance(preflight, Mapping):
        declared = str(preflight.get("inventory_digest") or "").strip()
    if declared and declared not in {declared_order_digest, sorted_digest}:
        raise RepairError("source preflight inventory digest mismatch")
    return normalized, declared or sorted_digest


def authorize_source_run(
    source_run: str | Path,
    *,
    expected_universe_count: int = EXPECTED_UNIVERSE_COUNT,
    expected_success_count: int = EXPECTED_SUCCESS_COUNT,
    expected_failure_count: int = EXPECTED_FAILURE_COUNT,
    expected_invalid_kline_count: int = EXPECTED_INVALID_KLINE_COUNT,
    expected_other_failure_count: int = EXPECTED_OTHER_FAILURE_COUNT,
    expected_severe_failure_count: int | None = 2,
) -> dict[str, Any]:
    """Validate the complete terminal FAILED_COVERAGE authorization chain."""

    manifest_path, result_path = _source_paths(source_run)
    if manifest_path is None:
        raise RepairError("source terminal manifest is required")
    manifest = _load_json(manifest_path)
    if not isinstance(manifest, Mapping):
        raise RepairError("source terminal manifest must be an object")
    schema = str(manifest.get("schema_version") or "")
    if schema != PRODUCTION_MANIFEST_SCHEMA:
        raise RepairError(f"source manifest schema is not terminal production v3: {schema}")
    status = str(manifest.get("status") or "").upper()
    reason = str(manifest.get("reason") or "").upper()
    # Production supervisors historically emitted ``FAILED_COVERAGE`` for a
    # child coverage failure, while current terminal runs retain the generic
    # ``FAILED`` status with the precise ``child_nonzero_exit`` reason.  Do
    # not manufacture a child-side contract: the supervisor terminal status,
    # blocked diagnostics gate, and complete blocked result set are the
    # authoritative evidence.
    if status not in {"FAILED_COVERAGE", "FAILED"}:
        raise RepairError(f"source manifest is not an authorized failed terminal: status={status}; reason={reason}")
    if status == "FAILED" and reason != "CHILD_NONZERO_EXIT":
        raise RepairError(f"source FAILED terminal reason is not child_nonzero_exit: {reason or 'missing'}")
    if manifest.get("ok") is not False:
        raise RepairError("source terminal manifest must have ok=false")
    run_id = str(manifest.get("run_id") or "").strip()
    trade_date = str(manifest.get("trade_date") or "").strip()
    if not run_id or not trade_date:
        raise RepairError("source terminal manifest run_id/trade_date is required")
    try:
        date.fromisoformat(trade_date)
    except ValueError as exc:
        raise RepairError(f"source trade_date is invalid: {trade_date}") from exc
    run_root = manifest_path.parent.resolve()
    child_error_path, child_error_declared_sha = _artifact_ref_info(
        manifest, keys=("child_error", "child_error_path"), run_root=run_root
    )
    blocked_path, blocked_declared_sha = _artifact_ref_info(
        manifest,
        keys=("blocked_scan_diagnostics", "blocked_diagnostics", "blocked_scan"),
        run_root=run_root,
    )
    if child_error_path.parent.resolve() != blocked_path.parent.resolve():
        raise RepairError(
            "source child_error and blocked diagnostics must be sibling artifacts in the same run directory"
        )
    embedded_result = result_path.resolve() == blocked_path.resolve()
    if not embedded_result and len({manifest_path.resolve(), child_error_path.resolve(), blocked_path.resolve(), result_path.resolve()}) != 4:
        raise RepairError("source terminal artifacts must be distinct")
    child_error = _load_json(child_error_path)
    blocked = _load_json(blocked_path)
    if not isinstance(child_error, Mapping) or child_error.get("ok") is not False:
        raise RepairError("source child_error must be structured with ok=false")
    child_schema = str(child_error.get("schema_version") or "")
    if child_schema not in {PRODUCTION_MANIFEST_SCHEMA, "a_share_daily_run_manifest_v2", "a_share_daily_child_error_v1"}:
        raise RepairError(f"source child_error schema is unsupported: {child_schema}")
    child_status = str(child_error.get("status") or "").upper()
    if child_status and child_status not in {"FAILED", "FAILED_COVERAGE", "FAILED_PREFLIGHT"}:
        raise RepairError(f"source child_error status is not failed: {child_status}")
    if str(child_error.get("run_id") or "").strip() != run_id or str(child_error.get("trade_date") or "").strip() != trade_date:
        raise RepairError("source child_error identity mismatch")
    if not isinstance(blocked, Mapping) or str(blocked.get("schema_version") or "") != BLOCKED_DIAGNOSTICS_SCHEMA:
        raise RepairError("source blocked diagnostics schema is invalid")
    blocked_run_id = str(blocked.get("run_id") or "").strip()
    if blocked_run_id and blocked_run_id != run_id:
        raise RepairError("source blocked diagnostics run_id mismatch")
    if str(blocked.get("trade_date") or "").strip() != trade_date:
        raise RepairError("source blocked diagnostics trade_date mismatch")

    def _check_child_artifact_sha(payload: Mapping[str, Any], aliases: Sequence[str], path: Path, label: str) -> None:
        containers: list[Mapping[str, Any]] = [payload]
        for key in ("artifacts", "files", "terminal_artifacts", "source_artifacts"):
            nested = payload.get(key)
            if isinstance(nested, Mapping):
                containers.append(nested)
        for container in containers:
            for alias in aliases:
                if alias not in container:
                    continue
                value = container.get(alias)
                declared = value.get("sha256") if isinstance(value, Mapping) else value
                declared_text = str(declared or "").strip().lower()
                if len(declared_text) != 64 or declared_text != _sha256_file(path):
                    raise RepairError(f"source child_error {label} SHA mismatch")

    if isinstance(child_error, Mapping):
        _check_child_artifact_sha(
            child_error,
            ("blocked_diagnostics_sha256", "blocked_scan_diagnostics_sha256", "blocked_sha256", "blocked_diagnostics", "blocked_scan_diagnostics"),
            blocked_path,
            "blocked_diagnostics",
        )
        _check_child_artifact_sha(
            child_error,
            ("scan_results_sha256", "results_sha256", "scan_results", "results"),
            result_path,
            "scan_results",
        )
        _check_child_artifact_sha(
            child_error,
            ("manifest_sha256", "terminal_manifest_sha256"),
            manifest_path,
            "manifest",
        )

    def _declared_counts(value: Mapping[str, Any]) -> dict[str, int]:
        """Extract optional published coverage counts from terminal artifacts."""
        candidates: list[Mapping[str, Any]] = [value]
        for key in ("counts", "coverage", "summary", "coverage_gate"):
            nested = value.get(key)
            if isinstance(nested, Mapping):
                candidates.append(nested)
        aliases = {
            "universe_count": ("universe_count", "universe", "expected_universe_count"),
            "success_count": ("success_count", "success", "ok_count"),
            "failure_count": ("failure_count", "failure", "failed_count"),
            "invalid_kline_count": ("invalid_kline_count", "invalid_kline", "invalid"),
            "other_failure_count": ("other_failure_count", "other_failure", "other"),
        }
        result: dict[str, int] = {}
        for name, names in aliases.items():
            for candidate in candidates:
                found = next((candidate[key] for key in names if key in candidate and candidate[key] not in (None, "")), None)
                if found is not None:
                    try:
                        result[name] = int(found)
                    except (TypeError, ValueError) as exc:
                        raise RepairError(f"source count is not an integer: {name}") from exc
                    break
        return result

    summary = blocked.get("summary")
    if not isinstance(summary, Mapping) or summary.get("publishable") is not False:
        raise RepairError("source blocked diagnostics must be non-publishable")
    gate = summary.get("coverage_gate")
    if not isinstance(gate, Mapping) or gate.get("passed") is not False:
        raise RepairError("source blocked diagnostics coverage gate is not blocked")

    # A production ``FAILED`` terminal must carry the complete result list in
    # blocked_scan_diagnostics.json.  Keep the old scan-results fallback only
    # for legacy FAILED_COVERAGE fixtures (and the pre-v4 tiny test fixtures)
    # that predate this terminal contract; it is never used for the real
    # 5,018-symbol authorization path.
    blocked_rows: list[dict[str, Any]] | None = None
    blocked_result_payload = blocked.get("results")
    if blocked_result_payload is not None:
        blocked_rows = _result_rows(blocked)
    elif status == "FAILED" and int(expected_universe_count) == EXPECTED_UNIVERSE_COUNT:
        raise RepairError("source blocked diagnostics must contain complete results")
    elif status == "FAILED":
        # Compatibility for pre-v4 miniature fixtures that have no complete
        # blocked result payload.  Real production authorization (5,018 rows)
        # takes the branch above and never requires child_error fields.
        gate_candidates: list[Any] = [child_error.get("coverage_gate")]
        child_summary = child_error.get("summary")
        if isinstance(child_summary, Mapping):
            gate_candidates.append(child_summary.get("coverage_gate"))
        child_gate = next((item for item in gate_candidates if isinstance(item, Mapping)), None)
        if not isinstance(child_gate, Mapping) or child_gate.get("passed") is not False:
            raise RepairError("source child_error lacks an explicit failed coverage gate")
    result_payload = _load_json(result_path)
    rows = _result_rows(result_payload)
    # Honour a declared scan-results digest when the terminal manifest carries
    # one (the path itself was resolved by _source_paths above).
    declared_result_sha: str | None = None
    for container in (manifest.get("scan_results"), manifest.get("results"), manifest.get("files")):
        value = container.get("results") if isinstance(container, Mapping) and "results" in container else container
        if isinstance(value, Mapping):
            candidate = str(value.get("sha256") or value.get("sha") or "").strip().lower()
            if candidate:
                declared_result_sha = candidate
                break
    if declared_result_sha and (len(declared_result_sha) != 64 or declared_result_sha != _sha256_file(result_path)):
        raise RepairError("source scan results SHA mismatch")
    counts = _mapping_counts(rows)
    severe_count = _severe_failure_count(rows)
    for name, raw_path in {
        "cache_root": CLI_CANONICAL_CACHE_ROOT,
        "staging_root": CLI_CANONICAL_STAGING_ROOT,
        "quarantine_root": CLI_CANONICAL_QUARANTINE_ROOT,
        "manifest_path": CLI_CANONICAL_MANIFEST,
        "journal_path": CLI_CANONICAL_JOURNAL,
        "lock_path": CLI_CANONICAL_LOCK,
        "state_root": CLI_CANONICAL_STATE_ROOT,
    }.items():
        _validate_no_reparse_components(raw_path, label=f"canonical {name}")
    expected = {
        "universe_count": int(expected_universe_count),
        "success_count": int(expected_success_count),
        "failure_count": int(expected_failure_count),
        "invalid_kline_count": int(expected_invalid_kline_count),
        "other_failure_count": int(expected_other_failure_count),
    }
    if counts != expected:
        raise RepairError(f"source coverage counts mismatch: expected={expected} actual={counts}")
    if blocked_rows is not None:
        blocked_counts = _mapping_counts(blocked_rows)
        blocked_severe_count = _severe_failure_count(blocked_rows)
        if blocked_counts != counts or blocked_severe_count != severe_count:
            raise RepairError(
                "source blocked diagnostics results coverage mismatch: "
                f"scan={counts}/{severe_count} blocked={blocked_counts}/{blocked_severe_count}"
            )
        # The complete blocked result set is the authority for a FAILED
        # terminal.  Recompute target rows from it rather than trusting an
        # independently emitted scan_results file.
        if status == "FAILED":
            rows = blocked_rows
            counts = blocked_counts
            severe_count = blocked_severe_count
    if expected_severe_failure_count is not None and (
        int(expected_universe_count) == EXPECTED_UNIVERSE_COUNT
        or int(expected_severe_failure_count) != 2
    ) and severe_count != int(expected_severe_failure_count):
        raise RepairError(
            "source severe failure count mismatch: "
            f"expected={int(expected_severe_failure_count)} actual={severe_count}"
        )
    for artifact_name, artifact in (("child_error", child_error), ("blocked_diagnostics", blocked)):
        declared_counts = _declared_counts(artifact)
        if declared_counts and any(declared_counts[key] != expected[key] for key in declared_counts):
            raise RepairError(f"source {artifact_name} coverage counts mismatch: {declared_counts}")
        # Child-error fields are optional diagnostics.  The terminal
        # authorization is bound by the recomputed result set above; missing
        # child-side count/gate fields are not grounds for rejection.
    for row in rows:
        if row.get("ok") is False and str(row.get("failure_class") or "").strip().lower() != "deterministic":
            raise RepairError("source failure is not deterministic")
    inventory, inventory_digest = _inventory_from_manifest(manifest)
    if len(inventory) != int(expected_universe_count):
        raise RepairError(
            f"source preflight inventory count mismatch: expected={int(expected_universe_count)} actual={len(inventory)}"
        )
    if len({str(item["path"]) for item in inventory}) != len(inventory) or any(int(item["size"]) <= 0 for item in inventory):
        raise RepairError("source preflight inventory is not a complete positive-size set")
    inventory_by_name = {str(item["path"]): item for item in inventory}
    target_rows = [row for row in rows if str(row.get("failure_code") or "").strip().lower() == "invalid_kline"]
    source_sha_by_symbol: dict[str, str] = {}
    for row in target_rows:
        symbol = normalize_cn_symbol(str(row.get("symbol") or row.get("code") or "").strip().lower())
        filename = f"{symbol.replace('.', '_')}.json"
        item = inventory_by_name.get(filename) or inventory_by_name.get(f"5M/{filename}")
        if item is None:
            matches = [
                candidate
                for candidate in inventory
                if Path(str(candidate.get("path") or "")).name == filename
            ]
            if len(matches) == 1:
                item = matches[0]
        if item is None:
            raise RepairError(f"source inventory lacks target SHA: {filename}")
        source_sha_by_symbol[symbol] = str(item["sha256"])
    return {
        "manifest_path": str(manifest_path.resolve()),
        "manifest_sha256": _artifact_sha(manifest_path),
        "child_error_path": str(child_error_path.resolve()),
        "child_error_sha256": _artifact_sha(child_error_path),
        "blocked_diagnostics_path": str(blocked_path.resolve()),
        "blocked_diagnostics_sha256": _artifact_sha(blocked_path),
        "scan_results_path": str(result_path.resolve()),
        "scan_results_sha256": _artifact_sha(result_path),
        "run_id": run_id,
        "trade_date": trade_date,
        "status": status,
        "counts": counts,
        "severe_failure_count": severe_count,
        "inventory_digest": inventory_digest,
        "source_sha_by_symbol": source_sha_by_symbol,
        "manifest": dict(manifest),
        "rows": rows,
    }


def select_invalid_kline_targets(
    source_run: str | Path,
    *,
    expected_count: int | None = DEFAULT_EXPECTED_COUNT,
) -> list[dict[str, Any]]:
    """Select only unique ``failure_code=invalid_kline`` rows from a failed run."""

    manifest_path, result_path = _source_paths(source_run)
    source_status = _source_failed_status(manifest_path)
    rows = _result_rows(_load_json(result_path))
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        code = str(row.get("failure_code") or "").strip().lower()
        if code != "invalid_kline":
            continue
        symbol = normalize_cn_symbol(str(row.get("symbol") or row.get("code") or "").strip().lower())
        if not symbol:
            raise RepairError("invalid_kline result has no legal CN symbol")
        if symbol in seen:
            raise RepairError(f"duplicate invalid_kline target: {symbol}")
        seen.add(symbol)
        selected.append(
            {
                "symbol": symbol,
                "failure_code": code,
                "failure_class": str(row.get("failure_class") or "deterministic"),
                "reason": str(row.get("reason") or ""),
                "source_result": row,
            }
        )
    selected.sort(key=lambda item: str(item["symbol"]))
    if expected_count is not None and len(selected) != int(expected_count):
        raise RepairError(
            f"source failed run invalid_kline count mismatch: expected={int(expected_count)} actual={len(selected)}"
        )
    return selected


# ---------------------------------------------------------------------------
# Hardened transaction implementation
# ---------------------------------------------------------------------------
#
# The first version of this utility pre-dated the production scanner's
# crash-safety contract.  Keep the small, direct Python API used by tests and
# operators, but replace its mutation path with a journaled transaction.  The
# definitions below intentionally shadow the legacy helpers above; retaining
# them in the source keeps old imports working while making the active path
# explicit and easy to audit.


def _raw_cache_rows(path: Path) -> list[Mapping[str, Any]]:
    try:
        payload = decode_cache_payload_bytes(_read_bytes_verified(Path(path), label=f"cache file:{path}"))
    except (OSError, KlineValidationError, TypeError, ValueError):
        return []
    rows = payload.get("rows") if isinstance(payload, Mapping) else payload
    return [item for item in rows if isinstance(item, Mapping)] if isinstance(rows, list) else []


def _contains_legacy_sentinel(rows: Iterable[Mapping[str, Any]]) -> bool:
    # The provider sentinel is a volume-only compatibility value.  Treating a
    # coincidentally tiny OHLC field as a legacy volume corruption would put an
    # unrelated price repair into the wrong category.
    for row in rows:
        for key in ("volume", "vol"):
            if key not in row:
                continue
            if is_tdx_cn_zero_sentinel(row[key]):
                return True
    return False


def classify_repair_target(path: str | Path) -> str:
    return "legacy_sentinel" if _contains_legacy_sentinel(_raw_cache_rows(Path(path))) else "clean_prior_topup"


def _canonical_dt_key(value: Any) -> str:
    parsed = parse_datetime(value)
    if parsed is None:
        raise RepairError(f"invalid trusted cache timestamp: {value!r}")
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def _decimal_number(value: Any):
    try:
        return parse_decimal_exact(value, field="overlap")
    except ValueError as exc:
        raise RepairError(f"non-numeric overlap value: {value!r}") from exc


def _overlap_restatement(
    old_rows: Sequence[Mapping[str, Any]],
    new_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    old_by_time: dict[str, Mapping[str, Any]] = {}
    for row in old_rows:
        key = _canonical_dt_key(row.get("time") or row.get("datetime") or row.get("date"))
        if key in old_by_time:
            raise RepairError(f"duplicate trusted cache timestamp: {key}")
        old_by_time[key] = row
    new_by_time: dict[str, Mapping[str, Any]] = {}
    for row in new_rows:
        key = _canonical_dt_key(row.get("time") or row.get("datetime") or row.get("date"))
        if key in new_by_time:
            raise RepairError(f"duplicate replacement timestamp: {key}")
        new_by_time[key] = row
    missing = sorted(set(old_by_time) - set(new_by_time))
    if missing:
        raise RepairError(f"replacement omits trusted cache timestamps: {missing[:3]}")
    for key, old in old_by_time.items():
        new = new_by_time[key]
        for field in ("open", "high", "low", "close", "volume"):
            if field not in old or field not in new:
                raise RepairError(f"replacement omits overlap field: {key} {field}")
            old_value = _decimal_number(old[field])
            new_value = _decimal_number(new[field])
            if field == "volume" and is_tdx_cn_zero_sentinel(old[field]):
                # Exact provider sentinel is the one historical value that a
                # repair is allowed to replace with the authoritative volume.
                continue
            if field != "volume" and abs(old_value - new_value) <= parse_decimal_exact("1e-12", field="overlap_tolerance"):
                # JSON float serialization may move a decimal by a few ulps;
                # keep a bounded price tolerance while volume remains exact.
                continue
            if old_value != new_value:
                return {"time": key, "field": field, "old": old_value, "new": new_value}
    return None


_OVERLAP_FIELDS = ("open", "high", "low", "close", "volume")
_OVERLAP_TOLERANCE = parse_decimal_exact("1e-12", field="overlap_tolerance")
_PRICE_TICK = parse_decimal_exact("0.01", field="price_tick")


def _canonical_row_projection(row: Mapping[str, Any]) -> dict[str, str]:
    """Return a JSON-safe, stable row projection for evidence digests."""

    return {
        "time": _canonical_dt_key(row.get("time") or row.get("datetime") or row.get("date")),
        **{
            field: _canonical_value_text(row[field], field=field)
            for field in _OVERLAP_FIELDS
            if field in row
        },
    }


def _rows_digest(rows: Sequence[Mapping[str, Any]]) -> str:
    projected = [_canonical_row_projection(row) for row in rows]
    return _sha256_bytes(_canonical_json(projected).encode("utf-8"))


def _collect_overlap_differences(
    old_rows: Sequence[Mapping[str, Any]],
    fetched_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Audit every overlap difference without selecting replacement values.

    Historical values are never adopted by this function.  It deliberately
    reports the complete overlap (including missing/extra timestamps) so a
    one-tick or volume restatement cannot be mistaken for a clean fetch.
    """

    old_by_time: dict[str, Mapping[str, Any]] = {}
    for row in old_rows:
        key = _canonical_dt_key(row.get("time") or row.get("datetime") or row.get("date"))
        if key in old_by_time:
            raise RepairError(f"duplicate trusted cache timestamp: {key}")
        old_by_time[key] = row
    fetched_by_time: dict[str, Mapping[str, Any]] = {}
    for row in fetched_rows:
        key = _canonical_dt_key(row.get("time") or row.get("datetime") or row.get("date"))
        if key in fetched_by_time:
            raise RepairError(f"duplicate fetched timestamp: {key}")
        fetched_by_time[key] = row

    serialization: list[dict[str, Any]] = []
    price_ticks: list[dict[str, Any]] = []
    sentinel_volume: list[dict[str, Any]] = []
    real_volume: list[dict[str, Any]] = []
    equal_count = 0
    for key in sorted(set(old_by_time) & set(fetched_by_time)):
        old = old_by_time[key]
        fetched = fetched_by_time[key]
        for field in _OVERLAP_FIELDS:
            if field not in old or field not in fetched:
                raise RepairError(f"replacement omits overlap field: {key} {field}")
            old_value = _decimal_number(old[field])
            fetched_value = _decimal_number(fetched[field])
            delta = fetched_value - old_value
            if delta == 0:
                equal_count += 1
                continue
            record = {
                "time": key,
                "field": field,
                "old": _canonical_value_text(old[field], field=field),
                "new": _canonical_value_text(fetched[field], field=field),
                "delta": format(delta.normalize(), "f"),
            }
            if field != "volume" and abs(delta) <= _OVERLAP_TOLERANCE:
                serialization.append(record)
            elif field != "volume":
                record["tick_delta"] = format((abs(delta) / _PRICE_TICK).normalize(), "f")
                price_ticks.append(record)
            elif is_tdx_cn_zero_sentinel(old[field]) or is_tdx_cn_zero_sentinel(fetched[field]):
                sentinel_volume.append(record)
            else:
                real_volume.append(record)

    missing = [
        {"time": key, "old": _canonical_row_projection(old_by_time[key])}
        for key in sorted(set(old_by_time) - set(fetched_by_time))
    ]
    extra = [
        {"time": key, "fetched": _canonical_row_projection(fetched_by_time[key])}
        for key in sorted(set(fetched_by_time) - set(old_by_time))
    ]
    counts = {
        "serialization": len(serialization),
        "price_ticks": len(price_ticks),
        "sentinel_volume": len(sentinel_volume),
        "real_volume": len(real_volume),
        "missing": len(missing),
        "extra": len(extra),
        "equal": equal_count,
    }
    return {
        "old_count": len(old_by_time),
        "fetched_count": len(fetched_by_time),
        "overlap_count": len(set(old_by_time) & set(fetched_by_time)),
        "counts": counts,
        "serialization": serialization,
        "price_ticks": price_ticks,
        "sentinel_volume": sentinel_volume,
        "real_volume": real_volume,
        "missing": missing,
        "extra": extra,
    }


def _prepare_policy_fetched_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    min_rows: int,
    cutoff_dt: datetime,
    calendar: TradingCalendar,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate candidate-bound rows while auditing rejected future/anomaly rows."""

    retained: list[Mapping[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for row in rows:
        dt = parse_datetime(row.get("time") or row.get("datetime") or row.get("date")) if isinstance(row, Mapping) else None
        if dt is None:
            raise RepairError("replacement contains an invalid timestamp")
        reason = ""
        if dt > cutoff_dt:
            reason = "future_after_cutoff"
        elif str(base_level or "").upper() == "5M" and dt.time() == LEGACY_13_00_TIME:
            reason = "legacy_13_00_excluded"
        if reason:
            rejected.append({
                "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason,
                "row_sha256": _sha256_bytes(_canonical_json(_canonical_row_projection(row)).encode("utf-8")),
            })
            continue
        retained.append(row)
    validated = _strict_replacement_rows(
        retained,
        base_level=base_level,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
        min_rows=min_rows,
        cutoff_dt=cutoff_dt,
        calendar=calendar,
    )
    return validated, rejected


def _merge_preserved_candidate_rows(
    old_view: Mapping[str, Any],
    fetched_rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    start_dt: datetime,
    cutoff_dt: datetime,
    min_rows: int,
    calendar: TradingCalendar,
) -> list[dict[str, Any]]:
    """Keep the authorized old view and append only the post-old-last tail."""

    old_rows = [dict(row) for row in old_view.get("validated_rows") or []]
    if not old_rows:
        raise RepairError("trusted cache has no canonical baseline")
    old_last = parse_datetime(old_rows[-1].get("time"))
    if old_last is None:
        raise RepairError("trusted cache baseline has no last timestamp")
    tail = []
    for row in fetched_rows:
        dt = parse_datetime(row.get("time"))
        if dt is None:
            raise RepairError("fetched candidate has an invalid timestamp")
        if dt > old_last:
            tail.append(dict(row))
    candidate = old_rows + tail
    if len(candidate) < int(min_rows):
        raise RepairError(f"preserved candidate has insufficient rows: {len(candidate)} < {int(min_rows)}")
    try:
        validated = validate_kline_rows(
            candidate,
            base_level=base_level,
            bar_time_semantics="end",
            market="cn_sh_sz",
        )
    except (KlineValidationError, TypeError, ValueError) as exc:
        raise RepairError(f"preserved candidate validation failed: {exc}") from exc
    last = parse_datetime(validated[-1].get("time")) if validated else None
    if last != cutoff_dt:
        raise RepairError(
            "preserved candidate last canonical datetime must equal source trade_date 15:00 cutoff: "
            f"expected={cutoff_dt.isoformat()} actual={last.isoformat() if last else 'missing'}"
        )
    previous: datetime | None = None
    for row in validated:
        dt = parse_datetime(row.get("time"))
        if dt is None or dt < start_dt or dt > cutoff_dt:
            raise RepairError("preserved candidate violates source time window")
        if previous is not None and dt <= previous:
            raise RepairError("preserved candidate timestamps are not strictly increasing")
        previous = dt
        try:
            calendar.require_open(dt.date())
        except (CalendarDataError, ValueError) as exc:
            raise RepairError(f"preserved candidate contains a non-open trading date: {dt.date()}") from exc
    return validated


def _strict_replacement_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    min_rows: int,
    cutoff_dt: datetime | None = None,
    calendar: TradingCalendar | None = None,
) -> list[dict[str, Any]]:
    try:
        validated = validate_kline_rows(
            list(rows),
            base_level=base_level,
            bar_time_semantics="end",
            market="cn_sh_sz",
        )
    except (KlineValidationError, TypeError, ValueError) as exc:
        raise RepairError(f"replacement validation failed: {exc}") from exc
    if len(validated) < int(min_rows):
        raise RepairError(f"replacement has insufficient rows: {len(validated)} < {int(min_rows)}")
    last: datetime | None = None
    for row in validated:
        dt = parse_datetime(row.get("time"))
        if dt is None or dt < start_dt:
            raise RepairError("replacement violates lower window bound")
        if str(base_level or "").upper() == "5M" and dt.time() == LEGACY_13_00_TIME:
            raise RepairError("replacement contains non-canonical legacy 13:00 timestamp")
        if cutoff_dt is not None:
            if dt > cutoff_dt:
                raise RepairError("replacement contains data after source trade_date 15:00 cutoff")
        elif dt >= end_dt_exclusive:
            raise RepairError("replacement violates strict cutoff")
        if last is not None and dt <= last:
            raise RepairError("replacement timestamps are not strictly increasing")
        last = dt
        if calendar is not None:
            try:
                calendar.require_open(dt.date())
            except (CalendarDataError, ValueError) as exc:
                raise RepairError(f"replacement contains a non-open trading date: {dt.date()}") from exc
    if cutoff_dt is not None and (last is None or last != cutoff_dt):
        # A source run for trade_date T authorizes exactly the closed 15:00
        # bar.  Accepting an earlier tail would make a seemingly valid
        # replacement silently incomplete, while accepting a later tail would
        # leak future data into the repair.
        raise RepairError(
            "replacement last canonical datetime must equal source trade_date 15:00 cutoff: "
            f"expected={cutoff_dt.isoformat()} actual={last.isoformat() if last else 'missing'}"
        )
    return validated


def _is_canonical_5m_session_end(dt: datetime) -> bool:
    """Return whether ``dt`` is a legal CN 5M session-end timestamp."""

    if dt.second != 0 or dt.microsecond != 0:
        return False
    minute = dt.hour * 60 + dt.minute
    if 9 * 60 + 35 <= minute <= 11 * 60 + 30:
        return (minute - (9 * 60 + 35)) % 5 == 0
    if 13 * 60 + 5 <= minute <= 15 * 60:
        return (minute - (13 * 60 + 5)) % 5 == 0
    return False


def _canonical_value_text(value: Any, *, field: str) -> str:
    number = _decimal_number(value)
    if not number.is_finite():
        raise RepairError(f"cache {field} is non-finite")
    if field == "volume" and is_tdx_cn_zero_sentinel(value):
        return str(number)
    return format(number.normalize(), "f")


def _cache_row_value_binding(row: Mapping[str, Any]) -> dict[str, str]:
    values: dict[str, str] = {}
    for field in ("open", "high", "low", "close", "volume"):
        if field not in row:
            raise RepairError(f"cache row lacks {field} value")
        values[field] = _canonical_value_text(row[field], field=field)
    opened = _decimal_number(row["open"])
    high = _decimal_number(row["high"])
    low = _decimal_number(row["low"])
    close = _decimal_number(row["close"])
    volume = _decimal_number(row["volume"])
    if opened <= 0 or high <= 0 or low <= 0 or close <= 0:
        raise RepairError("cache OHLC values must be positive")
    if volume < 0:
        raise RepairError("cache volume must be non-negative")
    if low > min(opened, close) or high < max(opened, close) or low > high:
        raise RepairError("cache OHLC relationship is invalid")
    return values


def _trusted_cache_view(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    cutoff_dt: datetime,
    calendar: TradingCalendar,
    symbol: str = "",
    source_sha256: str = "",
    expected_removed: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Split a trusted cache into canonical rows and explicit 13:00 removals.

    The production cache uses session-end semantics, so 13:00 is not a legal
    5M bar.  Nineteen historical files contain that exact lunch-boundary row;
    only those rows are tolerated, and only when they are on an OPEN A-share
    trading date.  Any other off-grid timestamp remains fail-closed.
    """

    if not rows:
        raise RepairError("trusted cache has no rows")
    level = str(base_level or "5M").upper()
    previous: datetime | None = None
    canonical_rows: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for raw in rows:
        if not isinstance(raw, Mapping):
            raise RepairError("trusted cache row is malformed")
        dt = parse_datetime(raw.get("time") or raw.get("datetime") or raw.get("date"))
        if dt is None:
            raise RepairError("trusted cache contains an invalid timestamp")
        if previous is not None and dt <= previous:
            raise RepairError("trusted cache timestamps are not strictly increasing")
        previous = dt
        if dt > cutoff_dt:
            raise RepairError("trusted cache contains data after source trade_date 15:00 cutoff")
        if level == "5M" and dt.time() == LEGACY_13_00_TIME:
            try:
                calendar.require_open(dt.date())
            except (CalendarDataError, ValueError) as exc:
                raise RepairError(f"legacy 13:00 row is not on an OPEN trading date: {dt.date()}") from exc
            values = _cache_row_value_binding(raw)
            removed.append({
                "symbol": str(symbol),
                "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "values": values,
                "source_sha256": str(source_sha256).lower(),
            })
            continue
        if level == "5M" and not _is_canonical_5m_session_end(dt):
            raise RepairError(f"trusted cache contains non-canonical session-end timestamp: {dt}")
        canonical_rows.append(dict(raw))
    if not canonical_rows:
        raise RepairError("trusted cache has no canonical rows after explicit removals")
    sanitized: list[dict[str, Any]] = []
    for raw in canonical_rows:
        item = dict(raw)
        if is_tdx_cn_zero_sentinel(item.get("volume", item.get("vol"))):
            item["volume"] = 0
        sanitized.append(item)
    try:
        validated = validate_kline_rows(
            sanitized,
            base_level=level,
            bar_time_semantics="end",
            market="cn_sh_sz",
        )
    except (KlineValidationError, TypeError, ValueError) as exc:
        raise RepairError(f"trusted cache timestamp/session grid is invalid: {exc}") from exc
    for row in validated:
        dt = parse_datetime(row.get("time"))
        if dt is None:
            raise RepairError("trusted cache contains an invalid canonical timestamp")
        try:
            calendar.require_open(dt.date())
        except (CalendarDataError, ValueError) as exc:
            raise RepairError(f"trusted cache contains a non-open trading date: {dt.date()}") from exc
    timestamps = [
        parse_datetime(row.get("time"))
        for row in validated
    ]
    if any(dt is None for dt in timestamps):
        raise RepairError("trusted cache contains an invalid canonical timestamp")
    timestamp_text = [dt.strftime("%Y-%m-%d %H:%M:%S") for dt in timestamps if dt is not None]
    if expected_removed is not None:
        expected = [dict(item) for item in expected_removed if isinstance(item, Mapping)]
        if _canonical_json(removed) != _canonical_json(expected):
            raise RepairError(
                f"legacy 13:00 removal binding changed for {symbol or 'cache'}"
            )
    return {
        "canonical_rows": canonical_rows,
        "validated_rows": validated,
        "timestamps": timestamp_text,
        "removed_legacy_13_00": removed,
        "earliest": min(dt for dt in timestamps if dt is not None),
    }


def _trusted_cache_earliest(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    cutoff_dt: datetime,
    calendar: TradingCalendar,
) -> datetime:
    """Validate trusted timestamp/session shape and return its earliest bar."""

    view = _trusted_cache_view(
        rows,
        base_level=base_level,
        cutoff_dt=cutoff_dt,
        calendar=calendar,
    )
    for row in view["validated_rows"]:
        dt = parse_datetime(row.get("time"))
        if dt is None:
            raise RepairError("trusted cache contains an invalid canonical timestamp")
        try:
            calendar.require_open(dt.date())
        except (CalendarDataError, ValueError) as exc:
            raise RepairError(f"trusted cache contains a non-open trading date: {dt.date()}") from exc
    return view["earliest"]


def _offline_plan_enabled(plan: Mapping[str, Any]) -> bool:
    """Return whether the v4 plan is the no-network sentinel-only workflow.

    The flag is explicit so legacy/non-strict unit fixtures keep their
    provider-fetch transaction semantics.  A v4 plan that omits the flag is
    therefore not silently treated as an offline mutation.
    """

    return (
        str(plan.get("schema_version") or "") == REPAIR_PLAN_SCHEMA_VERSION
        and str(plan.get("candidate_merge_revision") or "") == REPAIR_CANDIDATE_MERGE_REVISION
        and bool(plan.get("offline_repair"))
    )


def _offline_target_lists(plan: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the immutable mutation and deferred target lists from a plan."""

    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    target_by_symbol = {str(item.get("symbol") or ""): item for item in targets}
    if len(target_by_symbol) != len(targets) or not all(target_by_symbol):
        raise RepairError("offline plan targets must be unique and non-empty")
    raw_apply = plan.get("apply_targets")
    raw_deferred = plan.get("deferred_clean_targets")
    if raw_apply is None:
        apply_symbols = [str(item.get("symbol") or "") for item in targets if str(item.get("classification") or "") == "legacy_sentinel"]
    else:
        apply_symbols = [str(value) for value in raw_apply if str(value or "")]
    if raw_deferred is None:
        deferred_symbols = [str(item.get("symbol") or "") for item in targets if str(item.get("classification") or "") == "clean_prior_topup"]
    else:
        deferred_symbols = [str(value) for value in raw_deferred if str(value or "")]
    if set(apply_symbols) & set(deferred_symbols):
        raise RepairError("offline plan mutation/deferred target sets overlap")
    if set(apply_symbols) | set(deferred_symbols) != set(target_by_symbol):
        raise RepairError("offline plan mutation/deferred target sets do not cover targets")
    apply_targets = [target_by_symbol[symbol] for symbol in apply_symbols]
    deferred_targets = [target_by_symbol[symbol] for symbol in deferred_symbols]
    return apply_targets, deferred_targets


def _validate_offline_candidate_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    start_dt: datetime,
    cutoff_dt: datetime,
    min_rows: int,
    calendar: TradingCalendar,
    symbol: str = "",
) -> list[dict[str, Any]]:
    """Validate an authorized cache candidate without requiring a cutoff bar."""

    try:
        validated = validate_kline_rows(
            list(rows),
            base_level=base_level,
            bar_time_semantics="end",
            market="cn_sh_sz",
        )
    except (KlineValidationError, TypeError, ValueError) as exc:
        raise RepairError(f"offline candidate validation failed: {symbol}: {exc}") from exc
    if len(validated) < int(min_rows):
        raise RepairError(f"offline candidate has insufficient rows: {symbol}: {len(validated)} < {int(min_rows)}")
    previous: datetime | None = None
    for row in validated:
        dt = parse_datetime(row.get("time"))
        if dt is None or dt < start_dt or dt > cutoff_dt:
            raise RepairError(f"offline candidate violates source time window: {symbol}")
        if str(base_level or "").upper() == "5M" and dt.time() == LEGACY_13_00_TIME:
            raise RepairError(f"offline candidate contains legacy 13:00 timestamp: {symbol}")
        if previous is not None and dt <= previous:
            raise RepairError(f"offline candidate timestamps are not strictly increasing: {symbol}")
        previous = dt
        try:
            calendar.require_open(dt.date())
        except (CalendarDataError, ValueError) as exc:
            raise RepairError(f"offline candidate contains a non-open trading date: {symbol}") from exc
    return validated


def _offline_prepare_target(
    target: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    start_dt: datetime,
    cutoff_dt: datetime,
    min_rows: int,
    calendar: TradingCalendar,
) -> tuple[list[dict[str, Any]] | None, dict[str, Any], dict[str, Any]]:
    """Build the only allowed offline mutation from the bound active cache.

    Sentinel targets may only normalize the exact provider volume sentinel to
    zero and remove the explicitly bound legacy 13:00 row.  Clean targets are
    deliberately no-ops; no top-up, append, or network request is permitted.
    """

    symbol = str(target.get("symbol") or "")
    classification = str(target.get("classification") or "")
    view = _trusted_cache_view(
        rows,
        base_level=base_level,
        cutoff_dt=cutoff_dt,
        calendar=calendar,
        symbol=symbol,
        source_sha256=str(target.get("original_sha256") or ""),
        expected_removed=target.get("removed_legacy_13_00") or [],
    )
    candidate = list(view["validated_rows"])
    candidate = _validate_offline_candidate_rows(
        candidate,
        base_level=base_level,
        start_dt=start_dt,
        cutoff_dt=cutoff_dt,
        min_rows=min_rows,
        calendar=calendar,
        symbol=symbol,
    )
    sentinel_rows = [
        row for row in view["canonical_rows"]
        if is_tdx_cn_zero_sentinel(row.get("volume", row.get("vol")))
    ]
    removed = list(view.get("removed_legacy_13_00") or [])
    if classification == "clean_prior_topup":
        if sentinel_rows:
            raise RepairError(f"clean target contains legacy sentinel: {symbol}")
        if removed:
            raise RepairError(f"clean target requires a legacy 13:00 mutation: {symbol}")
        return None, view, {
            "classification": classification,
            "mutation_status": "NO_MUTATION_REQUIRED",
            "no_mutation_required": True,
            "sentinel_volume_normalized": 0,
            "removed_legacy_13_00": 0,
            "historical_values_adopted": 0,
        }
    if classification != "legacy_sentinel":
        raise RepairError(f"offline target classification is unsupported: {symbol}")
    if not sentinel_rows:
        raise RepairError(f"legacy sentinel target has no exact sentinel row: {symbol}")
    normalized = sum(
        1 for row in view["canonical_rows"]
        if is_tdx_cn_zero_sentinel(row.get("volume", row.get("vol")))
    )
    old_by_time = {
        _canonical_dt_key(row.get("time")): row for row in view["canonical_rows"]
    }
    candidate_by_time = {
        _canonical_dt_key(row.get("time")): row for row in candidate
    }
    removed_keys = {
        _canonical_dt_key(item.get("time")) for item in removed
    }
    # ``canonical_rows`` already excludes the explicitly bound 13:00 rows;
    # therefore the remaining baseline must be preserved exactly, while the
    # removal set must not accidentally appear in the candidate.
    if set(old_by_time) - set(candidate_by_time) or removed_keys & set(candidate_by_time):
        raise RepairError(f"offline candidate removed an unbound historical bar: {symbol}")
    for key, old_row in old_by_time.items():
        if key in removed_keys:
            continue
        new_row = candidate_by_time.get(key)
        if new_row is None:
            raise RepairError(f"offline candidate omitted historical bar: {symbol} {key}")
        for field in ("open", "high", "low", "close"):
            if _decimal_number(old_row[field]) != _decimal_number(new_row[field]):
                raise RepairError(f"offline candidate changed historical {field}: {symbol} {key}")
        old_volume = old_row.get("volume", old_row.get("vol"))
        new_volume = new_row.get("volume", new_row.get("vol"))
        if is_tdx_cn_zero_sentinel(old_volume):
            if _decimal_number(new_volume) != 0:
                raise RepairError(f"offline candidate did not normalize sentinel volume: {symbol} {key}")
        elif _decimal_number(old_volume) != _decimal_number(new_volume):
            raise RepairError(f"offline candidate changed historical volume: {symbol} {key}")
    summary = {
        "classification": classification,
        "mutation_status": "MUTATE_SENTINEL_OFFLINE",
        "no_mutation_required": False,
        "counts": {
            "sentinel_volume_normalized": normalized,
            "removed_legacy_13_00": len(removed),
            "historical_ohlc_changed": 0,
            "historical_values_adopted": 0,
        },
        "sentinel_volume_normalized": normalized,
        "removed_legacy_13_00": len(removed),
        "historical_values_adopted": 0,
    }
    return candidate, view, summary


def _default_plan_paths(
    cache_root: Path,
    *,
    strict_source: bool,
    state_root: str | Path | None,
    manifest_path: str | Path | None,
    journal_path: str | Path | None,
    staging_root: str | Path | None,
    quarantine_root: str | Path | None,
    lock_path: str | Path | None,
) -> dict[str, Path]:
    state = _resolve_path(state_root or DEFAULT_STATE_ROOT)
    if strict_source:
        # Strict plans are production transactions: the journal and manifest
        # live under the state root, and the lock is always the supervisor's
        # canonical lock.  Caller-supplied paths are checked below rather than
        # silently relocated.
        default_manifest = state / "a_share_kline_repair.json"
        default_journal = state / "a_share_kline_repair.journal.json"
        default_lock = state / "a_share_daily_scan.lock"
    else:
        default_manifest = cache_root.parent / "a_share_kline_repair.json"
        default_journal = cache_root.parent / "a_share_kline_repair.journal.json"
        default_lock = state / "a_share_daily_scan.lock"
    return _validate_non_overlapping_paths(
        {
            "cache_root": cache_root,
            "staging_root": staging_root or cache_root.parent / f"{cache_root.name}.repair-staging",
            "quarantine_root": quarantine_root or cache_root.parent / f"{cache_root.name}.repair-quarantine",
            "manifest_path": manifest_path or default_manifest,
            "journal_path": journal_path or default_journal,
            "lock_path": lock_path or default_lock,
        }
    )


def _active_cache_count(root: Path, base_level: str) -> int:
    directory = root / str(base_level).upper()
    return len(list(directory.glob("*.json"))) if directory.is_dir() else 0


def _plan_roots(plan: Mapping[str, Any]) -> dict[str, Path]:
    roots = plan.get("roots")
    if not isinstance(roots, Mapping):
        roots = {
            "cache_root": plan.get("cache_root"),
            "staging_root": plan.get("staging_root"),
            "quarantine_root": plan.get("quarantine_root"),
            "manifest_path": plan.get("manifest_path"),
            "journal_path": plan.get("journal_path"),
            "lock_path": plan.get("lock_path"),
        }
    if any(not roots.get(key) for key in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path")):
        raise RepairError("repair plan does not contain complete absolute roots")
    return _validate_non_overlapping_paths({key: str(value) for key, value in roots.items()})


def _validate_plan_paths(
    plan: Mapping[str, Any],
    *,
    manifest_path: str | Path | None = None,
    staging_root: str | Path | None = None,
    quarantine_root: str | Path | None = None,
    lock_path: str | Path | None = None,
    journal_path: str | Path | None = None,
) -> dict[str, Path]:
    roots = _plan_roots(plan)
    supplied = {
        "manifest_path": manifest_path,
        "staging_root": staging_root,
        "quarantine_root": quarantine_root,
        "lock_path": lock_path,
        "journal_path": journal_path,
    }
    strict = bool(plan.get("strict_source"))
    if strict:
        state_value = plan.get("state_root")
        if not state_value:
            raise RepairError("strict repair plan lacks state_root")
        state_path = _resolve_path(str(state_value))
        if roots["lock_path"] != state_path / "a_share_daily_scan.lock":
            raise RepairError("strict repair plan lock is not the production state lock")
    for name, value in supplied.items():
        if value is None:
            continue
        resolved = _resolve_path(value)
        if strict and resolved != roots[name]:
            raise RepairError(f"immutable repair plan path changed: {name}")
        roots[name] = resolved
    validated = _validate_non_overlapping_paths(roots)
    if strict:
        state_path = _resolve_path(str(plan.get("state_root")))
        for name in ("cache_root", "staging_root", "quarantine_root"):
            candidate = validated[name]
            if candidate == state_path or candidate in state_path.parents or state_path in candidate.parents:
                raise RepairError(f"strict repair path overlaps state_root: {name}")
    return validated


def _window_from_source(
    trade_date: str,
    *,
    lookback_days: int,
    calendar_path: str | Path,
) -> tuple[datetime, datetime, TradingCalendar]:
    try:
        day = date.fromisoformat(str(trade_date))
    except ValueError as exc:
        raise RepairError(f"invalid source trade_date: {trade_date}") from exc
    if day.weekday() >= 5:
        raise RepairError("source trade_date falls on a weekend")
    try:
        calendar = TradingCalendar(calendar_path)
        calendar.require_open(day)
    except (CalendarDataError, ValueError) as exc:
        raise RepairError(f"source trade_date is not an OPEN calendar day: {day}") from exc
    cutoff = datetime.combine(day, time(15, 0))
    # A lookback is a calendar-date window, not ``N*24h`` from the close.  A
    # 15:00-origin subtraction would silently drop the morning session on the
    # first day and make full/incremental replacement views disagree.
    start = datetime.combine(day - timedelta(days=max(1, int(lookback_days))), time.min)
    return start, cutoff, calendar


def build_repair_plan(
    source_run: str | Path,
    *,
    cache_root: str | Path,
    base_level: str = "5M",
    expected_count: int | None = DEFAULT_EXPECTED_COUNT,
    expected_legacy_sentinel_count: int | None = DEFAULT_LEGACY_SENTINEL_COUNT,
    expected_clean_prior_topup_count: int | None = DEFAULT_CLEAN_PRIOR_TOPUP_COUNT,
    strict_source: bool = True,
    state_root: str | Path | None = None,
    staging_root: str | Path | None = None,
    quarantine_root: str | Path | None = None,
    manifest_path: str | Path | None = None,
    journal_path: str | Path | None = None,
    lock_path: str | Path | None = None,
    lookback_days: int = 365,
    min_rows: int = 800,
    calendar_path: str | Path = DEFAULT_CALENDAR,
) -> dict[str, Any]:
    """Build an immutable, source-authorized plan without network or swaps."""
    if int(lookback_days) <= 0 or int(min_rows) <= 0:
        raise RepairError("lookback_days and min_rows must be positive")
    authorization: dict[str, Any] | None = None
    if strict_source:
        authorization = authorize_source_run(source_run)
        if expected_count is not None and int(expected_count) != int(authorization["counts"]["invalid_kline_count"]):
            raise RepairError("expected_count cannot override authorized source coverage")
        expected_count = int(authorization["counts"]["invalid_kline_count"])
    targets = select_invalid_kline_targets(source_run, expected_count=expected_count)
    root = _resolve_path(cache_root)
    level = str(base_level or "5M").upper()
    roots = _default_plan_paths(
        root,
        strict_source=bool(strict_source),
        state_root=state_root,
        manifest_path=manifest_path,
        journal_path=journal_path,
        staging_root=staging_root,
        quarantine_root=quarantine_root,
        lock_path=lock_path,
    )
    state_path = _resolve_path(state_root or DEFAULT_STATE_ROOT)
    if strict_source:
        expected_lock = state_path / "a_share_daily_scan.lock"
        if roots["lock_path"] != expected_lock:
            raise RepairError("strict repair plan lock must be state_root/a_share_daily_scan.lock")
        if roots["journal_path"] != state_path / "a_share_kline_repair.journal.json":
            raise RepairError("strict repair plan journal must reside at state_root")
        # A strict plan records the state root explicitly so recovery and the
        # supervisor cannot be pointed at a different transaction domain.
        if state_path == root or state_path in root.parents or root in state_path.parents:
            raise RepairError("strict repair state_root overlaps cache_root")
        source_root = _resolve_path(source_run)
        for name in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path"):
            candidate = roots[name]
            if candidate == source_root or candidate in source_root.parents or source_root in candidate.parents:
                raise RepairError(f"strict repair path overlaps source_run: {name}")
            if candidate == state_path or candidate in state_path.parents or state_path in candidate.parents:
                # The journal/manifest intentionally reside inside state_root;
                # the state directory itself is not a mutation target.  Other
                # mutable roots must remain disjoint from it.
                if name not in {"manifest_path", "journal_path"}:
                    raise RepairError(f"strict repair path overlaps state_root: {name}")
    if authorization:
        source_artifacts = {
            _resolve_path(str(authorization[key]))
            for key in ("manifest_path", "child_error_path", "blocked_diagnostics_path", "scan_results_path")
            if authorization.get(key)
        }
        for name in ("cache_root", "manifest_path", "journal_path", "staging_root", "quarantine_root"):
            candidate = roots[name]
            if candidate in source_artifacts or any(candidate in artifact.parents for artifact in source_artifacts):
                raise RepairError(f"repair path overlaps source artifact: {name}")
        if state_path in source_artifacts or any(state_path in artifact.parents for artifact in source_artifacts):
            raise RepairError("repair state_root overlaps source artifact")
    start_dt: datetime | None = None
    cutoff_dt: datetime | None = None
    calendar: TradingCalendar | None = None
    trade_date = authorization.get("trade_date") if authorization else None
    if strict_source:
        _source_window_start, cutoff_dt, calendar = _window_from_source(
            str(trade_date), lookback_days=lookback_days, calendar_path=calendar_path
        )
    planned: list[dict[str, Any]] = []
    source_sha_by_symbol = dict(authorization.get("source_sha_by_symbol") or {}) if authorization else {}
    old_earliest: datetime | None = None
    removed_legacy_records: list[dict[str, Any]] = []
    for target in targets:
        symbol = str(target["symbol"])
        path = cache_path_for_symbol(root, symbol, level).resolve()
        if not path.is_file():
            raise RepairError(f"target cache file is missing: {path}")
        raw = _read_bytes_verified(path, label=f"cache source:{symbol}")
        rows = _raw_cache_rows(path)
        trusted_view: dict[str, Any] | None = None
        if strict_source and cutoff_dt is not None and calendar is not None:
            source_sha = str(source_sha_by_symbol.get(symbol) or "")
            trusted_view = _trusted_cache_view(
                rows,
                base_level=level,
                cutoff_dt=cutoff_dt,
                calendar=calendar,
                symbol=symbol,
                source_sha256=_sha256_bytes(raw),
            )
            for canonical_row in trusted_view["validated_rows"]:
                dt = parse_datetime(canonical_row.get("time"))
                if dt is None:
                    raise RepairError(f"trusted cache contains an invalid canonical timestamp: {symbol}")
                try:
                    calendar.require_open(dt.date())
                except (CalendarDataError, ValueError) as exc:
                    raise RepairError(f"trusted cache contains a non-open trading date: {dt.date()}") from exc
            candidate_earliest = trusted_view["earliest"]
            old_earliest = candidate_earliest if old_earliest is None else min(old_earliest, candidate_earliest)
        item = {
            **target,
            "symbol": symbol,
            "cache_path": str(path),
            "original_sha256": _sha256_bytes(raw),
            "original_size": len(raw),
            "original_row_count": len(rows),
            "classification": classify_repair_target(path),
        }
        item["mutation_status"] = (
            "MUTATE_SENTINEL_OFFLINE"
            if item["classification"] == "legacy_sentinel"
            else "NO_MUTATION_REQUIRED"
        )
        item["apply_required"] = item["classification"] == "legacy_sentinel"
        item["no_mutation_required"] = item["classification"] == "clean_prior_topup"
        if item["no_mutation_required"]:
            item["post_sha256"] = item["original_sha256"]
            item["active_post_sha256"] = item["original_sha256"]
        if strict_source:
            item["source_inventory_sha256"] = source_sha_by_symbol.get(symbol, "")
            if not item["source_inventory_sha256"]:
                raise RepairError(f"source inventory SHA missing for target: {symbol}")
            if item["source_inventory_sha256"] != item["original_sha256"]:
                raise RepairError(f"source inventory/cache SHA drift for target: {symbol}")
            if trusted_view is None:
                raise RepairError(f"strict source cache view missing for target: {symbol}")
            item["trusted_canonical_timestamps"] = list(trusted_view["timestamps"])
            item["trusted_canonical_timestamp_count"] = len(trusted_view["timestamps"])
            item["trusted_canonical_timestamps_sha256"] = _sha256_bytes(
                _canonical_json(trusted_view["timestamps"]).encode("utf-8")
            )
            item["removed_legacy_13_00"] = list(trusted_view["removed_legacy_13_00"])
            if item["classification"] == "clean_prior_topup" and item["removed_legacy_13_00"]:
                raise RepairError(f"clean prior-topup target has an unbound legacy 13:00 row: {symbol}")
            removed_legacy_records.extend(trusted_view["removed_legacy_13_00"])
        planned.append(item)
    if strict_source:
        if old_earliest is None or cutoff_dt is None:
            raise RepairError("strict source plan cannot derive a trusted replacement window")
        # The lower bound is derived from the actual trusted cache, not a
        # caller-controlled lookback approximation.  This prevents a repair
        # from silently dropping the first old timestamp.
        start_dt = old_earliest
    counts: dict[str, int] = {}
    for target in planned:
        category = str(target["classification"])
        counts[category] = counts.get(category, 0) + 1
    if expected_legacy_sentinel_count is not None and counts.get("legacy_sentinel", 0) != int(expected_legacy_sentinel_count):
        raise RepairError(
            f"legacy sentinel classification mismatch: expected={int(expected_legacy_sentinel_count)} actual={counts.get('legacy_sentinel', 0)}"
        )
    if expected_clean_prior_topup_count is not None and counts.get("clean_prior_topup", 0) != int(expected_clean_prior_topup_count):
        raise RepairError(
            f"clean-prior-topup classification mismatch: expected={int(expected_clean_prior_topup_count)} actual={counts.get('clean_prior_topup', 0)}"
        )
    removed_file_symbols = {str(item.get("symbol") or "") for item in removed_legacy_records}
    removed_summary = {
        "file_count": len(removed_file_symbols),
        "row_count": len(removed_legacy_records),
        "records": removed_legacy_records,
    }
    body: dict[str, Any] = {
        "schema_version": REPAIR_PLAN_SCHEMA_VERSION,
        "repair_policy": REPAIR_POLICY,
        "repair_policy_revision": REPAIR_POLICY_REVISION,
        "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
        "offline_repair": bool(strict_source),
        "source_run": str(_resolve_path(source_run)),
        "cache_root": str(root),
        "base_level": level,
        "strict_source": bool(strict_source),
        "target_count": len(planned),
        "source_authorized_target_count": len(planned),
        "source_authorized_count": len(planned),
        "apply_target_count": counts.get("legacy_sentinel", 0),
        "deferred_clean_target_count": counts.get("clean_prior_topup", 0),
        "classification_counts": counts,
        "targets": planned,
        "apply_targets": [
            str(item.get("symbol") or "")
            for item in planned
            if str(item.get("classification") or "") == "legacy_sentinel"
        ],
        "deferred_clean_targets": [
            str(item.get("symbol") or "")
            for item in planned
            if str(item.get("classification") or "") == "clean_prior_topup"
        ],
        "created_at": iso_now(),
        "min_rows": int(min_rows),
        "lookback_days": int(lookback_days),
        "roots": {key: str(value) for key, value in roots.items()},
        "state_root": str(state_path),
        "manifest_path": str(roots["manifest_path"]),
        "journal_path": str(roots["journal_path"]),
        "lock_path": str(roots["lock_path"]),
        "audit_path": str(roots["journal_path"].with_name("a_share_kline_repair.apply.audit.json")),
        "staging_root": str(roots["staging_root"]),
        "quarantine_root": str(roots["quarantine_root"]),
        "removed_legacy_13_00": removed_summary,
        "calendar_path": str(_resolve_path(calendar_path)) if strict_source else "",
        "calendar_sha256": _sha256_file(_resolve_path(calendar_path)) if strict_source else "",
        "window": {
            "trade_date": str(trade_date or ""),
            "start_dt": start_dt.isoformat() if start_dt else "",
            "cutoff_dt": cutoff_dt.isoformat() if cutoff_dt else "",
            "end_dt_exclusive": (cutoff_dt + timedelta(minutes=5)).isoformat() if cutoff_dt else "",
        },
    }
    if authorization:
        body["source_authorization"] = {
            key: value
            for key, value in authorization.items()
            if key not in {"manifest", "rows"}
        }
        body["source_authorization_digest"] = _source_authorization_digest(body["source_authorization"])
    body["plan_digest"] = _plan_digest(body)
    return body


def _manifest_defaults(plan: Mapping[str, Any], *, mode: str, manifest_path: Path) -> dict[str, Any]:
    roots = plan.get("roots") if isinstance(plan.get("roots"), Mapping) else {}
    payload = {
        "schema_version": REPAIR_SCHEMA_VERSION,
        "threat_model": dict(REPAIR_THREAT_MODEL),
        "mode": mode,
        "repair_policy": str(plan.get("repair_policy") or ""),
        "repair_policy_revision": str(plan.get("repair_policy_revision") or ""),
        "candidate_merge_revision": str(plan.get("candidate_merge_revision") or ""),
        "status": "PLANNED" if mode == "dry-run" else "STARTED",
        "manifest": str(manifest_path.resolve()),
        "plan_digest": str(plan.get("plan_digest") or ""),
        "plan": dict(plan),
        "plan_path": str(plan.get("plan_path") or ""),
        "canary_receipt_path": str(plan.get("canary_receipt_path") or ""),
        "canary_audit_path": str(plan.get("canary_audit_path") or ""),
        "audit_path": str(plan.get("audit_path") or ""),
        "canary_audit_sha256": str(plan.get("canary_audit_sha256") or ""),
        "canary_candidate_merge_digest": str(plan.get("canary_candidate_merge_digest") or ""),
        "audit_sha256": str(plan.get("audit_sha256") or ""),
        "candidate_merge_digest": str(plan.get("candidate_merge_digest") or ""),
        "historical_values_adopted": int(plan.get("historical_values_adopted") or 0),
        "source_run": plan.get("source_run"),
        "cache_root": plan.get("cache_root"),
        "base_level": plan.get("base_level"),
        "target_count": plan.get("target_count"),
        "source_authorized_target_count": plan.get("source_authorized_target_count"),
        "source_authorized_count": plan.get("source_authorized_count"),
        "apply_target_count": plan.get("apply_target_count"),
        "deferred_clean_target_count": plan.get("deferred_clean_target_count"),
        "offline_repair": bool(plan.get("offline_repair")),
        "apply_targets": list(plan.get("apply_targets") or []),
        "deferred_clean_targets": list(plan.get("deferred_clean_targets") or []),
        "classification_counts": dict(plan.get("classification_counts") or {}),
        "removed_legacy_13_00": dict(plan.get("removed_legacy_13_00") or {}),
        "targets": list(plan.get("targets") or []),
        "roots": dict(roots),
        "journal_path": plan.get("journal_path"),
        "window": dict(plan.get("window") or {}),
        "min_rows": plan.get("min_rows"),
        "created_at": plan.get("created_at") or iso_now(),
    }
    if isinstance(plan.get("source_authorization"), Mapping):
        payload["source_authorization"] = dict(plan.get("source_authorization") or {})
    return payload


def _write_immutable_plan(plan: Mapping[str, Any], plan_path: Path) -> dict[str, Any]:
    candidate = dict(plan)
    _validate_plan_digest(candidate)
    if plan_path.is_file():
        prior = _load_json(plan_path)
        if not isinstance(prior, Mapping):
            raise RepairError("repair plan file is not an object")
        _validate_plan_digest(prior)
        if str(prior.get("plan_digest")) != str(candidate.get("plan_digest")):
            raise RepairError("repair plan is immutable and already differs")
        return dict(prior)
    _atomic_json(plan_path, candidate)
    return candidate


def _is_sha256_text(value: Any) -> bool:
    return bool(_SHA256_RE.fullmatch(str(value or "").strip()))


def _artifact_declared_plan_digest(payload: Mapping[str, Any]) -> str:
    declared = str(payload.get("plan_digest") or "").strip()
    if declared:
        return declared
    embedded = payload.get("plan")
    if isinstance(embedded, Mapping):
        return str(embedded.get("plan_digest") or "").strip()
    return ""


def _canonical_artifact_is_current(path: Path, *, expected_plan_digest: str) -> bool:
    """Return whether a terminal canonical artifact is already v4/current.

    An unreadable artifact is intentionally stale.  The archive operation must
    preserve it before the new v4 plan is written rather than silently
    overwriting evidence that cannot be parsed.
    """

    try:
        payload = _load_json(path)
    except RepairError:
        return False
    if not isinstance(payload, Mapping):
        return False
    name = path.name.lower()
    if name.endswith(".plan.json"):
        schema_ok = str(payload.get("schema_version") or "") == REPAIR_PLAN_SCHEMA_VERSION
    elif name.endswith(".canary.receipt.json"):
        schema_ok = str(payload.get("schema_version") or "") == CANARY_RECEIPT_SCHEMA_VERSION
        schema_ok = schema_ok and str(payload.get("status") or "") == "CANARY_SUCCEEDED"
    elif name.endswith(".canary.audit.json"):
        schema_ok = str(payload.get("schema_version") or "") == CANARY_RECEIPT_SCHEMA_VERSION
        schema_ok = schema_ok and str(payload.get("status") or "") == "CANARY_AUDIT"
    elif name.endswith(".apply.audit.json"):
        schema_ok = str(payload.get("schema_version") or "") == CANARY_RECEIPT_SCHEMA_VERSION
        schema_ok = schema_ok and str(payload.get("status") or "") == "APPLY_AUDIT"
    elif name.endswith(".journal.json"):
        schema_ok = str(payload.get("schema_version") or "") == REPAIR_JOURNAL_SCHEMA_VERSION
    else:
        schema_ok = str(payload.get("schema_version") or "") == REPAIR_SCHEMA_VERSION
    if not schema_ok or _artifact_declared_plan_digest(payload) != expected_plan_digest:
        return False
    if name.endswith(".plan.json"):
        try:
            _validate_plan_digest(payload)
        except RepairError:
            return False
    embedded_plan = payload.get("plan")
    if isinstance(embedded_plan, Mapping):
        if str(embedded_plan.get("plan_digest") or "") != expected_plan_digest:
            return False
        try:
            _validate_plan_digest(embedded_plan)
        except RepairError:
            return False
    return True


def _canonical_terminal_artifact_paths(*, manifest_path: Path, plan_path: Path) -> list[Path]:
    paths = [
        _lexical_path(plan_path),
        _lexical_path(manifest_path),
        _lexical_path(_lexical_path(manifest_path).with_name(f"{_lexical_path(manifest_path).stem}.canary.receipt.json")),
        _lexical_path(_lexical_path(manifest_path).with_name(f"{_lexical_path(manifest_path).stem}.canary.audit.json")),
        _lexical_path(_lexical_path(CLI_CANONICAL_JOURNAL).with_name("a_share_kline_repair.apply.audit.json")),
        _lexical_path(CLI_CANONICAL_JOURNAL),
    ]
    result: list[Path] = []
    for path in paths:
        _validate_no_reparse_components(path, label=f"canonical artifact:{path.name}")
        if path not in result:
            result.append(path)
    return result


def _write_text_fsync(path: Path, text: str) -> None:
    path = _validate_no_reparse_components(path, label=f"text artifact:{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    _fsync_parent(path)


def _archive_stale_canonical_artifacts(
    plan: Mapping[str, Any],
    *,
    manifest_path: Path,
    plan_path: Path,
) -> dict[str, Any] | None:
    """Content-address and move stale canonical terminal artifacts.

    The move is deliberately performed only after the archive manifest and its
    SHA sidecar are durable.  This keeps the operation fail-closed: an archive
    failure cannot be followed by writing a new v4 plan, and stale artifacts are
    never deleted without a content-addressed copy.
    """

    expected_digest = str(plan.get("plan_digest") or "").strip()
    if not _is_sha256_text(expected_digest):
        raise RepairError("canonical artifact archive requires a valid incoming plan digest")
    # Validate the lexical production domain before even checking whether a
    # stale artifact exists.  In particular, do not let ``Path.resolve()`` on
    # a symlinked artifact select an external file for archival.
    _validate_no_reparse_components(CLI_CANONICAL_MANIFEST, label="canonical manifest")
    _validate_no_reparse_components(CLI_CANONICAL_JOURNAL, label="canonical journal")
    _validate_no_reparse_components(manifest_path, label="canonical manifest argument")
    _validate_no_reparse_components(plan_path, label="canonical plan argument")
    journal_path = _lexical_path(CLI_CANONICAL_JOURNAL)
    if journal_path.is_file():
        journal_payload = _load_json(journal_path)
        if not isinstance(journal_payload, Mapping) or not _journal_is_terminal_for_archive(journal_payload):
            raise RepairError("cannot archive a non-terminal canonical journal")
    stale = [
        path
        for path in _canonical_terminal_artifact_paths(manifest_path=manifest_path, plan_path=plan_path)
        if path.is_file() and not _canonical_artifact_is_current(path, expected_plan_digest=expected_digest)
    ]
    if not stale:
        return None

    archive_parent = _lexical_path(CLI_CANONICAL_MANIFEST).parent
    archive_root = archive_parent / "archive" / "a_share_kline_repair"
    _validate_lexical_containment(archive_root, archive_parent, label="canonical archive root")
    _validate_no_reparse_components(archive_root, label="canonical archive root")
    timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%S.%fZ")
    archive_dir = archive_root / timestamp
    if archive_dir.exists():
        archive_dir = archive_root / f"{timestamp}-{uuid.uuid4().hex[:8]}"
    files_dir = archive_dir / "artifacts"
    _validate_no_reparse_components(archive_dir, label="canonical archive timestamp directory")
    entries: list[dict[str, Any]] = []
    try:
        files_dir.mkdir(parents=True, exist_ok=False)
        for source in stale:
            _validate_no_reparse_components(source, label=f"canonical artifact:{source.name}")
            raw = _read_bytes_verified(source, label=f"canonical artifact:{source.name}")
            digest = _sha256_bytes(raw)
            archived = files_dir / f"{digest}-{source.name}"
            _validate_lexical_containment(archived, files_dir, label="canonical archive artifact")
            _validate_no_reparse_components(archived, label=f"canonical archive artifact:{source.name}")
            if not archived.exists():
                with archived.open("xb") as handle:
                    handle.write(raw)
                    handle.flush()
                    os.fsync(handle.fileno())
                _fsync_parent(archived)
            elif _sha256_file(archived) != digest:
                raise RepairError(f"canonical archive content collision: {archived}")
            entries.append({
                "source_path": str(source),
                "archived_path": str(archived),
                "sha256": digest,
                "size": len(raw),
            })
        archive_manifest = {
            "schema_version": CANONICAL_ARCHIVE_SCHEMA_VERSION,
            "created_at": iso_now(),
            "incoming_plan_digest": expected_digest,
            "source_manifest_path": str(_lexical_path(manifest_path)),
            "source_plan_path": str(_lexical_path(plan_path)),
            "files": entries,
            "move_policy": "archive_then_move_no_delete_v1",
        }
        archive_manifest_path = archive_dir / "archive_manifest.json"
        _atomic_json(archive_manifest_path, archive_manifest)
        archive_manifest_sha = _sha256_file(archive_manifest_path)
        archive_sha_path = archive_dir / "archive_manifest.sha256"
        _write_text_fsync(archive_sha_path, archive_manifest_sha + "\n")
        archive_sha_text = _read_bytes_verified(archive_sha_path, label="canonical archive manifest SHA").decode("utf-8").strip()
        if _sha256_file(archive_manifest_path) != archive_manifest_sha or archive_sha_text != archive_manifest_sha:
            raise RepairError("canonical archive manifest SHA verification failed")
        # ``os.replace`` moves the original into the already-hashed archive;
        # this is not deletion and leaves the canonical path free for v3.
        for entry in entries:
            source = _lexical_path(entry["source_path"])
            archived = _lexical_path(entry["archived_path"])
            _safe_replace(
                source,
                archived,
                expected_sha=str(entry["sha256"]),
                destination_root=files_dir,
                label=f"canonical archive move:{source.name}",
            )
            if _sha256_file(archived) != str(entry["sha256"]):
                raise RepairError(f"canonical archive moved content SHA mismatch: {source}")
    except Exception as exc:
        raise RepairError(f"canonical stale artifact archive failed: {type(exc).__name__}: {exc}") from exc
    return {
        "schema_version": CANONICAL_ARCHIVE_SCHEMA_VERSION,
        "path": str(_lexical_path(archive_dir)),
        "manifest_path": str(_lexical_path(archive_dir / "archive_manifest.json")),
        "manifest_sha256": archive_manifest_sha,
        "file_count": len(entries),
        "files": entries,
    }


def _journal_is_terminal_for_archive(payload: Mapping[str, Any]) -> bool:
    status = str(payload.get("status") or "").upper()
    phase = str(payload.get("phase") or "").upper()
    if phase in {"IN_PROGRESS", "PREPARED", "QUARANTINE_PENDING", "QUARANTINED", "REPLACEMENT_PENDING", "MANIFEST_PENDING", "RECOVERY_REQUIRED", "RESTORING", "ROLLING_BACK"}:
        return False
    return status in {"COMMITTED", "ROLLED_BACK"} or phase in {"COMMITTED", "ROLLED_BACK"}


_TERMINAL_MANIFEST_STATUSES = {"DRY_RUN", "APPLIED", "ROLLED_BACK"}

_NONTERMINAL_MANIFEST_STATUSES = {
    "PLANNED",
    "STARTED",
    "IN_PROGRESS",
    "PREPARED",
    "APPLYING",
    "QUARANTINE_PENDING",
    "QUARANTINED",
    "REPLACEMENT_PENDING",
    "MANIFEST_PENDING",
    "RECOVERY_REQUIRED",
    "RESTORING",
    "ROLLING_BACK",
}


def _manifest_is_terminal(payload: Mapping[str, Any]) -> bool:
    status = str(payload.get("status") or "").strip().upper()
    return bool(status) and status not in _NONTERMINAL_MANIFEST_STATUSES


def _validate_terminal_manifest_reentry(
    payload: Mapping[str, Any],
    plan: Mapping[str, Any],
    *,
    manifest_path: Path,
    roots: Mapping[str, Path],
    plan_path: Path,
) -> str:
    """Validate an immutable terminal manifest before a dry-run early return."""

    status = str(payload.get("status") or "").strip().upper()
    if status not in _TERMINAL_MANIFEST_STATUSES:
        raise RepairError(f"same-plan manifest has unsupported terminal status: {status or 'missing'}")
    if str(payload.get("schema_version") or "") != REPAIR_SCHEMA_VERSION:
        raise RepairError("same-plan terminal manifest schema is unsupported")
    if _canonical_json(payload.get("threat_model") or {}) != _canonical_json(REPAIR_THREAT_MODEL):
        raise RepairError("same-plan terminal manifest threat_model is missing or differs")
    if str(payload.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("same-plan terminal manifest digest differs from requested plan")
    embedded = payload.get("plan")
    if not isinstance(embedded, Mapping):
        raise RepairError("same-plan terminal manifest lacks embedded plan")
    _validate_plan_digest(embedded)
    if _canonical_json(dict(embedded)) != _canonical_json(dict(plan)):
        raise RepairError("same-plan terminal manifest embedded plan differs")
    if str(embedded.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("same-plan terminal embedded plan digest differs")

    _validate_no_reparse_components(manifest_path, label="terminal manifest")
    manifest_value = payload.get("manifest") or payload.get("manifest_path")
    if _lexical_path(manifest_value or "") != _lexical_path(manifest_path):
        raise RepairError("same-plan terminal manifest path is not canonical")
    declared_roots = payload.get("roots")
    if not isinstance(declared_roots, Mapping):
        raise RepairError("same-plan terminal manifest roots are missing")
    if set(declared_roots) != set(roots):
        raise RepairError("same-plan terminal manifest roots are incomplete")
    for name, expected_path in roots.items():
        value = declared_roots.get(name)
        if value in (None, ""):
            raise RepairError(f"same-plan terminal manifest root is missing: {name}")
        _validate_no_reparse_components(value, label=f"terminal manifest roots.{name}")
        if _lexical_path(value) != _lexical_path(expected_path):
            raise RepairError(f"same-plan terminal manifest root drift: {name}")

    _validate_no_reparse_components(plan_path, label="terminal plan")
    if not plan_path.is_file():
        raise RepairError("same-plan terminal canonical plan file is missing")
    persisted_plan = _load_json(plan_path)
    if not isinstance(persisted_plan, Mapping):
        raise RepairError("same-plan terminal canonical plan is not an object")
    _validate_plan_digest(persisted_plan)
    if _canonical_json(dict(persisted_plan)) != _canonical_json(dict(plan)):
        raise RepairError("same-plan terminal canonical plan differs")
    if _lexical_path(payload.get("plan_path") or "") != _lexical_path(plan_path):
        raise RepairError("same-plan terminal manifest plan_path differs")

    plan_targets = [item for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    payload_targets = [item for item in payload.get("targets") or [] if isinstance(item, Mapping)]
    for item in plan_targets:
        if not str(item.get("symbol") or "") or not _is_sha256_text(item.get("original_sha256")):
            raise RepairError("same-plan terminal plan target identity is invalid")
    if status == "DRY_RUN":
        if len(payload_targets) != len(plan_targets) or _canonical_json(payload_targets) != _canonical_json(plan_targets):
            raise RepairError("same-plan DRY_RUN targets differ from plan")
    else:
        def identity(item: Mapping[str, Any]) -> tuple[str, str, str]:
            return (
                str(item.get("symbol") or ""),
                str(item.get("cache_path") or ""),
                str(item.get("original_sha256") or "").lower(),
            )

        expected_targets = {identity(item) for item in plan_targets}
        actual_targets = {identity(item) for item in payload_targets}
        if len(payload_targets) != len(actual_targets) or actual_targets != expected_targets:
            raise RepairError(f"same-plan {status} target set differs from plan")
        for item in payload_targets:
            if not _is_sha256_text(item.get("original_sha256")):
                raise RepairError(f"same-plan {status} target original SHA is invalid")
            if not _is_sha256_text(item.get("post_sha256")):
                raise RepairError(f"same-plan {status} target post SHA is invalid")
    return status


def _prepare_canonical_journal_before_dry_run(
    plan: Mapping[str, Any],
    *,
    roots: Mapping[str, Path],
) -> Mapping[str, Any] | None:
    """Recover a non-terminal canonical journal while the production lock is held."""

    _validate_no_reparse_components(CLI_CANONICAL_JOURNAL, label="canonical journal")
    journal_path = _lexical_path(CLI_CANONICAL_JOURNAL)
    if not journal_path.is_file():
        return None
    journal = _load_json(journal_path)
    if not isinstance(journal, Mapping):
        raise RepairError("canonical journal must be an object before dry-run")
    if _journal_is_terminal_for_archive(journal):
        return journal
    embedded_plan = journal.get("plan")
    if not isinstance(embedded_plan, Mapping):
        raise RepairError("non-terminal canonical journal lacks immutable plan")
    if str(embedded_plan.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("non-terminal canonical journal belongs to a different plan")
    # ``lock_held=True`` is mandatory: calling the public recovery entry point
    # without it would try to acquire the already-held production lock again.
    recover_repair_journal(
        journal_path,
        lock_path=roots["lock_path"],
        lock_held=True,
    )
    if not journal_path.is_file():
        return None
    recovered = _load_json(journal_path)
    if not isinstance(recovered, Mapping) or not _journal_is_terminal_for_archive(recovered):
        raise RepairError("canonical journal recovery did not reach COMMITTED/ROLLED_BACK")
    return recovered


def dry_run_repair(plan: Mapping[str, Any], *, manifest_path: str | Path) -> dict[str, Any]:
    _validate_plan_digest(plan)
    path = _resolve_path(manifest_path)
    roots = _plan_roots(plan)
    strict = bool(plan.get("strict_source"))
    if strict and path != roots["manifest_path"]:
        raise RepairError("dry-run manifest path differs from immutable plan")
    if strict and path == CLI_CANONICAL_MANIFEST.resolve():
        expected_plan_path = _canonical_plan_path()
        expected_receipt_path = _canonical_canary_receipt_path()
        expected_audit_path = _canonical_canary_audit_path()
        expected_apply_audit_path = _canonical_apply_audit_path()
        if plan.get("plan_path") not in (None, "") and _resolve_path(str(plan.get("plan_path"))) != expected_plan_path:
            raise RepairError("strict dry-run plan_path is not canonical")
        if plan.get("canary_receipt_path") not in (None, "") and _resolve_path(str(plan.get("canary_receipt_path"))) != expected_receipt_path:
            raise RepairError("strict dry-run canary_receipt_path is not canonical")
        if plan.get("canary_audit_path") not in (None, "") and _resolve_path(str(plan.get("canary_audit_path"))) != expected_audit_path:
            raise RepairError("strict dry-run canary_audit_path is not canonical")
        if plan.get("audit_path") not in (None, "") and _resolve_path(str(plan.get("audit_path"))) != expected_apply_audit_path:
            raise RepairError("strict dry-run audit_path is not canonical")
        plan_path = expected_plan_path
        expected_receipt = expected_receipt_path
        expected_audit = expected_audit_path
        expected_apply_audit = expected_apply_audit_path
    else:
        plan_path = _resolve_path(plan.get("plan_path") or path.with_name(path.stem + ".plan.json"))
        expected_receipt = plan_path.with_name(plan_path.stem + ".canary.receipt.json")
        expected_audit = plan_path.with_name(plan_path.stem + ".canary.audit.json")
        expected_apply_audit = (
            _resolve_path(str(plan.get("audit_path")))
            if plan.get("audit_path") not in (None, "")
            else plan_path.with_name(plan_path.stem + ".apply.audit.json")
        )
    plan_for_write = dict(plan)
    plan_for_write["plan_path"] = str(plan_path)
    plan_for_write["canary_receipt_path"] = str(expected_receipt)
    plan_for_write["canary_audit_path"] = str(expected_audit)
    plan_for_write["audit_path"] = str(expected_apply_audit)
    if (
        plan_for_write.get("plan_path") != plan.get("plan_path")
        or plan_for_write.get("canary_receipt_path") != plan.get("canary_receipt_path")
        or plan_for_write.get("canary_audit_path") != plan.get("canary_audit_path")
        or plan_for_write.get("audit_path") != plan.get("audit_path")
    ):
        # The plan digest covers the plan path as well; rebuild only for the
        # first dry-run invocation, then persist that exact immutable object.
        plan_for_write["plan_digest"] = _plan_digest(plan_for_write)
    canonical_strict = strict and path == CLI_CANONICAL_MANIFEST.resolve()
    if canonical_strict:
        # Terminal re-entry must remain source/calendar independent.  The
        # full source/calendar gate is deferred until after recovery and only
        # runs when this invocation must create a new DRY_RUN manifest.
        recovery_roots = _validate_recovery_canonical_roots(
            plan_for_write,
            require_targets=False,
        )
        roots = {**roots, **recovery_roots}
    lock_context = RunLock(roots["lock_path"] if canonical_strict else CLI_CANONICAL_LOCK) if canonical_strict else nullcontext()
    with lock_context:
        archive_info = None
        prior_manifest: Mapping[str, Any] | None = None
        if path.is_file():
            try:
                prior_manifest = _load_json(path)
            except RepairError:
                # Unreadable canonical artifacts are intentionally handled by
                # the content-addressed stale-artifact archive below.
                prior_manifest = None
            if (
                isinstance(prior_manifest, Mapping)
                and str(prior_manifest.get("plan_digest") or "") == str(plan_for_write.get("plan_digest") or "")
                and _manifest_is_terminal(prior_manifest)
            ):
                if canonical_strict:
                    terminal_roots = _validate_recovery_canonical_roots(
                        plan_for_write,
                        require_targets=False,
                    )
                else:
                    terminal_roots = roots
                _validate_terminal_manifest_reentry(
                    prior_manifest,
                    plan_for_write,
                    manifest_path=path,
                    roots=terminal_roots,
                    plan_path=plan_path,
                )
                # A validated terminal manifest is an immutable transaction
                # result.  A repeated dry-run for the same plan must not
                # downgrade it to DRY_RUN or refresh its timestamps/content.
                return dict(prior_manifest)
        if canonical_strict:
            # Only a non-terminal/no-match manifest may trigger journal
            # recovery.  A FAILED or unknown same-plan status is rejected
            # above without touching any artifact.
            _prepare_canonical_journal_before_dry_run(plan_for_write, roots=roots)
        if canonical_strict:
            # No terminal re-entry was found, so this is a fresh dry-run and
            # may now bind the current source/calendar bytes.
            _validate_strict_canonical_roots(plan_for_write)
            archive_info = _archive_stale_canonical_artifacts(
                plan_for_write,
                manifest_path=path,
                plan_path=plan_path,
            )
        saved_plan = _write_immutable_plan(plan_for_write, plan_path)
        if strict and path == CLI_CANONICAL_MANIFEST.resolve() and _canonical_canary_receipt_path().is_file():
            prior_receipt = _load_json(_canonical_canary_receipt_path())
            if not isinstance(prior_receipt, Mapping) or str(prior_receipt.get("plan_digest") or "") != str(saved_plan.get("plan_digest") or ""):
                raise RepairError("canonical canary receipt already belongs to a different plan")
        if path.is_file():
            prior_manifest = _load_json(path)
            if isinstance(prior_manifest, Mapping) and str(prior_manifest.get("plan_digest") or "") != str(saved_plan.get("plan_digest") or ""):
                raise RepairError("canonical apply manifest already belongs to a different plan")
        payload = _manifest_defaults(saved_plan, mode="dry-run", manifest_path=path)
        payload.update({"status": "DRY_RUN", "completed_at": iso_now(), "network_called": False, "plan_path": str(plan_path)})
        if archive_info is not None:
            payload["canonical_archive"] = archive_info
        _atomic_json(path, payload)
        return payload


def canary_repair(
    plan: Mapping[str, Any],
    *,
    receipt_path: str | Path | None = None,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Run the strict canary under the canonical repair lock."""

    _validate_plan_digest(plan)
    if fetcher is not None:
        raise RepairError("strict production canary forbids custom fetcher")
    if receipt_path is not None and _resolve_path(receipt_path) != _canonical_canary_receipt_path():
        raise RepairError("strict canary receipt_path override is forbidden")
    roots = _validate_strict_canonical_roots(plan)
    with RunLock(roots["lock_path"]):
        _validate_strict_apply_plan(plan)
        return _canary_repair_locked(plan, receipt_path=receipt_path, fetcher=fetcher)


def _offline_candidate_merge_digest(records: Sequence[Mapping[str, Any]]) -> str:
    body = [
        {
            "symbol": str(item.get("symbol") or ""),
            "candidate_sha256": str(item.get("candidate_sha256") or ""),
            "historical_values_adopted": int(item.get("historical_values_adopted") or 0),
            "mutation_status": str(item.get("mutation_status") or ""),
        }
        for item in records
    ]
    return _sha256_bytes(_canonical_json(body).encode("utf-8"))


def _offline_target_map(records: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for record in records:
        symbol = str(record.get("symbol") or "")
        result[symbol] = {
            "classification": str(record.get("classification") or ""),
            "mutation_status": str(record.get("mutation_status") or ""),
            "no_mutation_required": bool(record.get("no_mutation_required")),
            "original_sha256": str(record.get("original_sha256") or ""),
            "candidate_sha256": str(record.get("candidate_sha256") or ""),
            "staged_sha256": str(record.get("staged_sha256") or ""),
            "row_count": int(record.get("row_count") or 0),
            "first_dt": str(record.get("first_dt") or ""),
            "last_dt": str(record.get("last_dt") or ""),
        }
    return {symbol: result[symbol] for symbol in sorted(result)}


def _offline_canary_repair_locked(
    plan: Mapping[str, Any],
    *,
    receipt_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run the v4 canary entirely from source-authorized active cache bytes."""

    strict = bool(plan.get("strict_source"))
    transaction_path = _lexical_path if strict else _resolve_path
    _ensure_source_authorization_shas(plan)
    _ensure_target_shas(plan)
    roots = _plan_roots(plan)
    for name in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path"):
        declared = plan.get(name)
        if declared not in (None, "") and transaction_path(str(declared)) != roots[name]:
            raise RepairError(f"offline canary plan top-level/root mismatch: {name}")
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    try:
        start_dt = datetime.fromisoformat(str(window.get("start_dt") or ""))
        cutoff_dt = datetime.fromisoformat(str(window.get("cutoff_dt") or ""))
    except ValueError as exc:
        raise RepairError("offline canary plan window is invalid") from exc
    calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
    expected_calendar_sha = str(plan.get("calendar_sha256") or "").lower()
    if expected_calendar_sha and not _file_has_sha(calendar_path, expected_calendar_sha):
        raise RepairError("offline canary calendar path/SHA drift")
    calendar = TradingCalendar(str(calendar_path))
    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    apply_targets, deferred_targets = _offline_target_lists(plan)
    if len(apply_targets) != int(plan.get("apply_target_count") or len(apply_targets)):
        raise RepairError("offline canary apply target count drift")
    if len(deferred_targets) != int(plan.get("deferred_clean_target_count") or len(deferred_targets)):
        raise RepairError("offline canary deferred target count drift")
    receipt = _canary_receipt_path(plan) if receipt_path is None else transaction_path(receipt_path)
    audit_path = _canary_audit_path(plan)
    if receipt.is_file():
        prior = _load_json(receipt)
        if isinstance(prior, Mapping) and prior.get("status") == "CANARY_SUCCEEDED" and str(prior.get("plan_digest") or "") == str(plan.get("plan_digest") or ""):
            return _validate_canary_receipt(plan, receipt_path=receipt)
        raise RepairError("canary receipt is immutable and already differs")
    staging_root = roots["staging_root"] / "canary" / str(plan.get("plan_digest") or "")[:16]
    if staging_root == roots["cache_root"] or staging_root in roots["cache_root"].parents or roots["cache_root"] in staging_root.parents:
        raise RepairError("offline canary staging overlaps active cache")
    records: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    try:
        for target in targets:
            symbol = str(target.get("symbol") or "")
            old_path = transaction_path(str(target.get("cache_path") or ""))
            try:
                original_sha = _sha256_file(old_path)
                if original_sha != str(target.get("original_sha256") or "").lower():
                    raise RepairError(f"offline canary source cache SHA drift: {symbol}")
                rows = _raw_cache_rows(old_path)
                candidate, view, summary = _offline_prepare_target(
                    target,
                    rows,
                    base_level=str(plan.get("base_level") or "5M"),
                    start_dt=start_dt,
                    cutoff_dt=cutoff_dt,
                    min_rows=int(plan.get("min_rows") or 0),
                    calendar=calendar,
                )
                first_dt = parse_datetime(view["validated_rows"][0].get("time"))
                last_dt = parse_datetime(view["validated_rows"][-1].get("time"))
                classification = str(target.get("classification") or "")
                record: dict[str, Any] = {
                    "symbol": symbol,
                    "classification": classification,
                    "status": "no_mutation_required" if candidate is None else "validated",
                    "mutation_status": str(summary.get("mutation_status") or "MUTATE_SENTINEL_OFFLINE"),
                    "no_mutation_required": bool(summary.get("no_mutation_required")),
                    "row_count": len(view["validated_rows"]),
                    "first_dt": first_dt.isoformat() if first_dt else "",
                    "last_dt": last_dt.isoformat() if last_dt else "",
                    "cutoff_dt": cutoff_dt.isoformat(),
                    "original_path": str(old_path),
                    "original_exists": old_path.is_file(),
                    "original_sha256": original_sha,
                    "active_pre_sha256": original_sha,
                    "active_post_sha256": original_sha if candidate is None else "",
                    "fetched_sha256": "",
                    "candidate_sha256": original_sha if candidate is None else "",
                    "staged_path": "",
                    "staged_exists": False,
                    "staged_sha256": "",
                    "replacement_sha256": original_sha if candidate is None else "",
                    "source_inventory_sha256": str(target.get("source_inventory_sha256") or ""),
                    "removed_legacy_13_00": list(target.get("removed_legacy_13_00") or []),
                    "overlap_diff_summary": summary,
                    "rejected_rows": [],
                    "endpoint_evidence": [],
                    "historical_values_adopted": 0,
                    "network_called": False,
                    "overlap_restatement": None,
                }
                if candidate is not None:
                    staged_path = transaction_path(write_cached_klines(
                        staging_root,
                        symbol,
                        candidate,
                        base_level=str(plan.get("base_level") or "5M"),
                        bar_time_semantics="end",
                        market="cn_sh_sz",
                    ))
                    _validate_no_reparse_components(staged_path, label=f"offline canary staging:{symbol}")
                    loaded = load_cached_klines(
                        staging_root,
                        symbol,
                        str(plan.get("base_level") or "5M"),
                        bar_time_semantics="end",
                        market="cn_sh_sz",
                    )
                    _validate_offline_candidate_rows(
                        loaded,
                        base_level=str(plan.get("base_level") or "5M"),
                        start_dt=start_dt,
                        cutoff_dt=cutoff_dt,
                        min_rows=int(plan.get("min_rows") or 0),
                        calendar=calendar,
                        symbol=symbol,
                    )
                    staged_sha = _sha256_file(staged_path)
                    record.update({
                        "candidate_sha256": staged_sha,
                        "staged_path": str(staged_path),
                        "staged_exists": staged_path.is_file(),
                        "staged_sha256": staged_sha,
                        "replacement_sha256": staged_sha,
                    })
                records.append(record)
            except Exception as exc:
                failure = {
                    "symbol": symbol,
                    "classification": str(target.get("classification") or ""),
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "original_path": str(target.get("cache_path") or ""),
                    "original_sha256": str(target.get("original_sha256") or ""),
                    "source_inventory_sha256": str(target.get("source_inventory_sha256") or ""),
                    "endpoint_evidence": [],
                    "network_called": False,
                    "historical_values_adopted": 0,
                }
                records.append(failure)
                failed.append(failure)
        if failed:
            detail = "; ".join(f"{item['symbol']}: {item['error']}" for item in failed)
            raise RepairError(f"offline canary target validation failed: {detail}")
    except Exception as exc:
        failure_audit = {
            "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
            "status": "CANARY_FAILED",
            "plan_digest": str(plan.get("plan_digest") or ""),
            "repair_policy": REPAIR_POLICY,
            "repair_policy_revision": REPAIR_POLICY_REVISION,
            "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
            "offline_repair": True,
            "network_called": False,
            "targets": records,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "created_at": iso_now(),
        }
        failure_audit["audit_sha256"] = _sha256_bytes(_canonical_json(failure_audit).encode("utf-8"))
        _atomic_json(audit_path, failure_audit)
        raise
    candidate_merge_digest = _offline_candidate_merge_digest(records)
    target_map = _offline_target_map(records)
    audit_payload = {
        "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
        "status": "CANARY_AUDIT",
        "plan_digest": str(plan.get("plan_digest") or ""),
        "repair_policy": REPAIR_POLICY,
        "repair_policy_revision": REPAIR_POLICY_REVISION,
        "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
        "offline_repair": True,
        "network_called": False,
        "apply_target_count": len(apply_targets),
        "deferred_clean_target_count": len(deferred_targets),
        "mutation_target_count": len(apply_targets),
        "no_mutation_target_count": len(deferred_targets),
        "candidate_merge_digest": candidate_merge_digest,
        "historical_values_adopted": 0,
        "offline_target_map": target_map,
        "targets": records,
        "evidence": [],
        "created_at": iso_now(),
    }
    audit_sha = _sha256_bytes(_canonical_json(audit_payload).encode("utf-8"))
    audit_payload["audit_sha256"] = audit_sha
    _atomic_json(audit_path, audit_payload)
    auth = plan.get("source_authorization") if isinstance(plan.get("source_authorization"), Mapping) else {}
    payload = {
        "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
        "status": "CANARY_SUCCEEDED",
        "plan_digest": str(plan.get("plan_digest") or ""),
        "repair_policy": REPAIR_POLICY,
        "repair_policy_revision": REPAIR_POLICY_REVISION,
        "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
        "offline_repair": True,
        "network_called": False,
        "source_authorization_digest": str(plan.get("source_authorization_digest") or _source_authorization_digest(auth)),
        "source_run": plan.get("source_run"),
        "run_id": auth.get("run_id") if isinstance(auth, Mapping) else "",
        "trade_date": auth.get("trade_date") if isinstance(auth, Mapping) else "",
        "staging_root": str(staging_root.resolve()),
        "canary_audit_path": str(audit_path.resolve()),
        "audit_sha256": audit_sha,
        "candidate_merge_digest": candidate_merge_digest,
        "historical_values_adopted": 0,
        "apply_target_count": len(apply_targets),
        "deferred_clean_target_count": len(deferred_targets),
        "mutation_target_count": len(apply_targets),
        "no_mutation_target_count": len(deferred_targets),
        "offline_target_map": target_map,
        "window": {
            "start_dt": start_dt.isoformat(),
            "cutoff_dt": cutoff_dt.isoformat(),
            "end_dt_exclusive": (cutoff_dt + timedelta(minutes=5)).isoformat(),
        },
        "calendar": {"path": str(calendar_path), "sha256": expected_calendar_sha},
        "restatement": None,
        "removed_legacy_13_00": dict(plan.get("removed_legacy_13_00") or {}),
        "sample_identity": [
            {
                "symbol": str(item.get("symbol") or ""),
                "classification": str(item.get("classification") or ""),
                "original_sha256": str(item.get("original_sha256") or ""),
                "source_inventory_sha256": str(item.get("source_inventory_sha256") or ""),
            }
            for item in targets
        ],
        "targets": records,
        "evidence": [],
        "created_at": iso_now(),
    }
    _atomic_json(receipt, payload)
    return payload


def _canary_repair_locked(
    plan: Mapping[str, Any],
    *,
    receipt_path: str | Path | None = None,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Validate a bound sample using an immutable old-cache baseline.

    Fetched historical overlap is audit-only.  The staged candidate is the
    trusted, plan-authorized old view (with exact legacy sentinel normalization
    and bound 13:00 removals) plus bars strictly newer than its last timestamp.
    """
    if _offline_plan_enabled(plan):
        if fetcher is not None:
            raise RepairError("offline canary forbids custom fetcher")
        return _offline_canary_repair_locked(plan, receipt_path=receipt_path)
    if bool(plan.get("strict_source")) and fetcher is not None:
        raise RepairError("strict production canary forbids custom fetcher")
    strict = bool(plan.get("strict_source"))
    transaction_path = _lexical_path if strict else _resolve_path
    _ensure_source_authorization_shas(plan)
    _ensure_target_shas(plan)
    # ``canary_repair`` already performed the full canonical gate before
    # entering this locked helper.  Keep the helper usable with its isolated
    # unit-test root fixtures while retaining lexical transaction paths.
    roots = _plan_roots(plan)
    for name in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path"):
        declared = plan.get(name)
        if declared not in (None, "") and transaction_path(str(declared)) != roots[name]:
            raise RepairError(f"apply plan top-level/root mismatch: {name}")
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    start_dt = datetime.fromisoformat(str(window.get("start_dt")))
    cutoff_dt = datetime.fromisoformat(str(window.get("cutoff_dt")))
    calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
    expected_calendar_sha = str(plan.get("calendar_sha256") or "").lower()
    if not _file_has_sha(calendar_path, expected_calendar_sha):
        raise RepairError("canary calendar path/SHA drift")
    calendar = TradingCalendar(str(calendar_path))
    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    sentinel = sorted(
        (item for item in targets if str(item.get("classification") or "") == "legacy_sentinel"),
        key=lambda item: str(item.get("symbol") or ""),
    )
    topup = sorted(
        (item for item in targets if str(item.get("classification") or "") == "clean_prior_topup"),
        key=lambda item: str(item.get("symbol") or ""),
    )
    if len(sentinel) < 3 or len(topup) < 8:
        raise RepairError("canary requires at least 3 sentinel and 8 clean-prior-topup targets")
    selected = sentinel[:3] + topup[:8]
    sample_identity = [
        {
            "symbol": str(item.get("symbol") or ""),
            "classification": str(item.get("classification") or ""),
            "original_sha256": str(item.get("original_sha256") or ""),
            "source_inventory_sha256": str(item.get("source_inventory_sha256") or ""),
        }
        for item in selected
    ]
    receipt = _canary_receipt_path(plan) if receipt_path is None else transaction_path(receipt_path)
    audit_path = _canary_audit_path(plan)
    if receipt.is_file():
        prior = _load_json(receipt)
        if isinstance(prior, Mapping) and prior.get("status") == "CANARY_SUCCEEDED" and str(prior.get("plan_digest") or "") == str(plan.get("plan_digest") or ""):
            return _validate_canary_receipt(plan, receipt_path=receipt)
        raise RepairError("canary receipt is immutable and already differs")
    staging_root = roots["staging_root"] / "canary" / str(plan.get("plan_digest") or "")[:16]
    if staging_root == roots["cache_root"] or staging_root in roots["cache_root"].parents or roots["cache_root"] in staging_root.parents:
        raise RepairError("canary staging overlaps active cache")
    records: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []

    def evidence_sink(item: Mapping[str, Any]) -> None:
        evidence.append(dict(item))

    failed_targets: list[dict[str, Any]] = []
    try:
        for target in selected:
            try:
                symbol = str(target.get("symbol") or "")
                old_path = transaction_path(str(target.get("cache_path") or ""))
                old_rows = _raw_cache_rows(old_path)
                old_view = _trusted_cache_view(
                    old_rows,
                    base_level=str(plan.get("base_level") or "5M"),
                    cutoff_dt=cutoff_dt,
                    calendar=calendar,
                    symbol=symbol,
                    source_sha256=str(target.get("original_sha256") or ""),
                    expected_removed=target.get("removed_legacy_13_00") or [],
                )
                if fetcher is None:
                    rows = fetch_symbol_klines(
                        symbol=symbol,
                        base_level=str(plan.get("base_level") or "5M"),
                        start_dt=start_dt,
                        end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
                        market="cn_sh_sz",
                        evidence_sink=evidence_sink,
                    )
                else:
                    rows = fetcher(
                        symbol=symbol,
                        base_level=str(plan.get("base_level") or "5M"),
                        start_dt=start_dt,
                        end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
                        market="cn_sh_sz",
                    )
                    evidence_sink({
                        "symbol": symbol,
                        "endpoint": "diagnostic:custom_fetcher",
                        "attempt": 1,
                        "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": (cutoff_dt + timedelta(minutes=5)).isoformat()},
                        "page": 0,
                        "raw_sha256": _rows_digest(rows),
                        "normalized_sha256": _rows_digest(rows),
                        "observed_at": iso_now(),
                        "count": len(rows),
                        "sentinel_count": sum(1 for row in rows if is_tdx_cn_zero_sentinel(row.get("volume"))),
                        "rejected": [],
                    })
                fetched_sha = _rows_digest(rows)
                if bool(plan.get("strict_source")):
                    record_evidence = _bind_real_tdx_evidence(
                        evidence,
                        symbol=symbol,
                        start_dt=start_dt,
                        end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
                        cutoff_dt=cutoff_dt,
                        normalized_digest=fetched_sha,
                    )
                    _validate_real_tdx_evidence(
                        record_evidence,
                        symbol=symbol,
                        start_dt=start_dt,
                        end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
                        cutoff_dt=cutoff_dt,
                        normalized_digest=fetched_sha,
                    )
                else:
                    record_evidence = [dict(item) for item in evidence if str(item.get("symbol") or "") == symbol]
                validated, rejected = _prepare_policy_fetched_rows(
                    rows,
                    base_level=str(plan.get("base_level") or "5M"),
                    start_dt=start_dt,
                    end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
                    min_rows=int(plan.get("min_rows") or 0),
                    cutoff_dt=cutoff_dt,
                    calendar=calendar,
                )
                overlap = _collect_overlap_differences(old_view["canonical_rows"], validated)
                candidate = _merge_preserved_candidate_rows(
                    old_view,
                    validated,
                    base_level=str(plan.get("base_level") or "5M"),
                    start_dt=start_dt,
                    cutoff_dt=cutoff_dt,
                    min_rows=int(plan.get("min_rows") or 0),
                    calendar=calendar,
                )
                staged_path = transaction_path(write_cached_klines(
                    staging_root,
                    symbol,
                    candidate,
                    base_level=str(plan.get("base_level") or "5M"),
                    market="cn_sh_sz",
                ))
                _validate_no_reparse_components(staged_path, label=f"canary staging:{symbol}")
                loaded = load_cached_klines(staging_root, symbol, str(plan.get("base_level") or "5M"), bar_time_semantics="end", market="cn_sh_sz")
                if len(loaded) != len(candidate):
                    raise RepairError(f"canary staged row count mismatch: {symbol}")
                first_dt = parse_datetime(loaded[0].get("time")) if loaded else None
                last_dt = parse_datetime(loaded[-1].get("time")) if loaded else None
                if first_dt is None or last_dt is None or last_dt != cutoff_dt:
                    raise RepairError(f"canary staged time range is not bound to source cutoff: {symbol}")
                original_sha = _sha256_file(old_path) if old_path.is_file() else ""
                records.append({
                    "symbol": symbol,
                    "classification": str(target.get("classification") or ""),
                    "status": "validated",
                    "row_count": len(loaded),
                    "first_dt": first_dt.isoformat(),
                    "last_dt": last_dt.isoformat(),
                    "cutoff_dt": cutoff_dt.isoformat(),
                    "original_path": str(old_path),
                    "original_exists": old_path.is_file(),
                    "original_sha256": original_sha,
                    "active_pre_sha256": original_sha,
                    "active_post_sha256": "",
                    "fetched_sha256": fetched_sha,
                    "candidate_sha256": _sha256_file(staged_path),
                    "staged_path": str(staged_path),
                    "staged_exists": staged_path.is_file(),
                    "staged_sha256": _sha256_file(staged_path),
                    "replacement_sha256": _sha256_file(staged_path),
                    "source_inventory_sha256": str(target.get("source_inventory_sha256") or ""),
                    "removed_legacy_13_00": list(target.get("removed_legacy_13_00") or []),
                    "overlap_diff_summary": overlap,
                    "rejected_rows": rejected,
                    "endpoint_evidence": record_evidence,
                    "historical_values_adopted": 0,
                    "overlap_restatement": None,
                })
            except Exception as exc:
                failed_symbol = str(target.get("symbol") or "")
                if fetcher is not None and not any(str(item.get("symbol") or "") == failed_symbol for item in evidence):
                    evidence_sink({
                        "symbol": failed_symbol,
                        "endpoint": "diagnostic:custom_fetcher",
                        "attempt": 1,
                        "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": (cutoff_dt + timedelta(minutes=5)).isoformat()},
                        "page": "error",
                        "raw_sha256": "",
                        "normalized_sha256": "",
                        "observed_at": iso_now(),
                        "count": 0,
                        "sentinel_count": 0,
                        "rejected": [str(exc)],
                    })
                failure = {
                    "symbol": failed_symbol,
                    "classification": str(target.get("classification") or ""),
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "original_path": str(target.get("cache_path") or ""),
                    "original_sha256": str(target.get("original_sha256") or ""),
                    "source_inventory_sha256": str(target.get("source_inventory_sha256") or ""),
                    "endpoint_evidence": [dict(item) for item in evidence if str(item.get("symbol") or "") == failed_symbol],
                    "historical_values_adopted": 0,
                }
                records.append(failure)
                failed_targets.append(failure)
        if failed_targets:
            failed_symbols = ", ".join(str(item.get("symbol") or "") for item in failed_targets)
            failed_errors = "; ".join(
                f"{str(item.get('symbol') or '')}: {str(item.get('error_type') or 'Error')}: {str(item.get('error') or '')}"
                for item in failed_targets
            )
            raise RepairError(
                f"canary target validation failed for {len(failed_targets)} target(s): {failed_symbols}; "
                f"errors={failed_errors}"
            )
    except Exception as exc:
        failure_audit = {
            "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
            "status": "CANARY_FAILED",
            "plan_digest": str(plan.get("plan_digest") or ""),
            "repair_policy": REPAIR_POLICY,
            "repair_policy_revision": REPAIR_POLICY_REVISION,
            "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
            "targets": records,
            "evidence": evidence,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "created_at": iso_now(),
        }
        failure_audit["audit_sha256"] = _sha256_bytes(_canonical_json(failure_audit).encode("utf-8"))
        try:
            _atomic_json(audit_path, failure_audit)
        except Exception as audit_exc:
            raise RepairError(
                "canary failure audit persistence failed; "
                f"original={type(exc).__name__}: {exc}; "
                f"persistence={type(audit_exc).__name__}: {audit_exc}; "
                f"path={audit_path}"
            ) from audit_exc
        raise

    candidate_merge_body = [
        {"symbol": str(item.get("symbol") or ""), "candidate_sha256": str(item.get("candidate_sha256") or ""), "historical_values_adopted": 0}
        for item in records
    ]
    candidate_merge_digest = _sha256_bytes(_canonical_json(candidate_merge_body).encode("utf-8"))
    fixed11_candidate_map = _fixed11_candidate_map(records)
    if len(fixed11_candidate_map) != len(records):
        raise RepairError("canary fixed11 candidate map is incomplete")
    audit_payload = {
        "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
        "status": "CANARY_AUDIT",
        "plan_digest": str(plan.get("plan_digest") or ""),
        "repair_policy": REPAIR_POLICY,
        "repair_policy_revision": REPAIR_POLICY_REVISION,
        "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
        "candidate_merge_digest": candidate_merge_digest,
        "historical_values_adopted": 0,
        "fixed11_candidate_map": fixed11_candidate_map,
        "targets": records,
        "evidence": evidence,
        "created_at": iso_now(),
    }
    audit_sha = _sha256_bytes(_canonical_json(audit_payload).encode("utf-8"))
    audit_payload["audit_sha256"] = audit_sha
    _atomic_json(audit_path, audit_payload)
    payload = {
        "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
        "status": "CANARY_SUCCEEDED",
        "plan_digest": str(plan.get("plan_digest") or ""),
        "repair_policy": REPAIR_POLICY,
        "repair_policy_revision": REPAIR_POLICY_REVISION,
        "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
        "source_authorization_digest": str(plan.get("source_authorization_digest") or _source_authorization_digest(plan.get("source_authorization") or {})),
        "source_run": plan.get("source_run"),
        "run_id": (plan.get("source_authorization") or {}).get("run_id") if isinstance(plan.get("source_authorization"), Mapping) else "",
        "trade_date": (plan.get("source_authorization") or {}).get("trade_date") if isinstance(plan.get("source_authorization"), Mapping) else "",
        "staging_root": str(staging_root.resolve()),
        "canary_audit_path": str(audit_path.resolve()),
        "audit_sha256": audit_sha,
        "candidate_merge_digest": candidate_merge_digest,
        "historical_values_adopted": 0,
        "fixed11_candidate_map": fixed11_candidate_map,
        "window": {
            "start_dt": start_dt.isoformat(),
            "cutoff_dt": cutoff_dt.isoformat(),
            "end_dt_exclusive": (cutoff_dt + timedelta(minutes=5)).isoformat(),
        },
        "calendar": {
            "path": str(calendar_path),
            "sha256": expected_calendar_sha,
        },
        "restatement": None,
        "removed_legacy_13_00": dict(plan.get("removed_legacy_13_00") or {}),
        "sample_identity": sample_identity,
        "targets": records,
        "evidence": evidence,
        "created_at": iso_now(),
    }
    _atomic_json(receipt, payload)
    return payload


def _journal_target_paths(
    target: Mapping[str, Any],
    *,
    level: str,
    quarantine_root: Path,
    strict: bool = False,
) -> tuple[Path, Path]:
    path_fn = _lexical_path if strict else _resolve_path
    active = path_fn(str(target.get("cache_path") or ""))
    before = str(target.get("original_sha256") or "")
    q = quarantine_root / level / f"{active.name}.{before}.bak"
    staged = path_fn(str(target.get("staged_path") or ""))
    return q, staged


_JOURNAL_TARGET_IDENTITY_FIELDS = (
    "symbol",
    "cache_path",
    "before_sha256",
    "quarantine_path",
    "staged_path",
    "replacement_sha256",
    "rollback_tmp_path",
)


def _journal_targets_digest(records: Sequence[Mapping[str, Any]]) -> str:
    """Digest immutable target identity, excluding mutable transaction phase."""

    identities = [
        {field: str(record.get(field) or "") for field in _JOURNAL_TARGET_IDENTITY_FIELDS}
        for record in records
    ]
    return _sha256_bytes(_canonical_json(identities).encode("utf-8"))


def _journal_with_target_digest(journal: Mapping[str, Any]) -> dict[str, Any]:
    updated = dict(journal)
    records = [item for item in updated.get("targets") or [] if isinstance(item, Mapping)]
    digest = _journal_targets_digest(records)
    for field in ("target_records_digest", "targets_digest"):
        declared = str(updated.get(field) or "")
        if declared and declared != digest:
            raise RepairError("repair journal target records digest mismatch")
        updated[field] = digest
    return updated


def _new_journal(
    plan: Mapping[str, Any],
    *,
    operation: str,
    manifest_path: Path,
    roots: Mapping[str, Path],
    targets: Sequence[Mapping[str, Any]],
    manifest_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    level = str(plan.get("base_level") or "5M").upper()
    path_fn = _lexical_path if bool(plan.get("strict_source")) else _resolve_path
    records: list[dict[str, Any]] = []
    for target in targets:
        q, staged = _journal_target_paths(
            target,
            level=level,
            quarantine_root=roots["quarantine_root"],
            strict=bool(plan.get("strict_source")),
        )
        record = {
            "symbol": str(target.get("symbol") or ""),
            "cache_path": str(path_fn(str(target.get("cache_path") or ""))),
            "before_sha256": str(target.get("original_sha256") or ""),
            "quarantine_path": str(q),
            "staged_path": str(staged),
            "replacement_sha256": str(target.get("staged_sha256") or target.get("post_sha256") or ""),
            "rollback_tmp_path": "",
            "phase": "PLANNED",
        }
        records.append(record)
    journal = {
        "schema_version": REPAIR_JOURNAL_SCHEMA_VERSION,
        "operation": operation,
        "repair_policy": str(plan.get("repair_policy") or ""),
        "repair_policy_revision": str(plan.get("repair_policy_revision") or ""),
        "candidate_merge_revision": str(plan.get("candidate_merge_revision") or ""),
        "status": "PREPARED",
        "phase": "PREPARED",
        "manifest_path": str(manifest_path),
        "plan_digest": str(plan.get("plan_digest") or ""),
        "plan": dict(plan),
        "roots": {key: str(value) for key, value in roots.items()},
        "targets": records,
        "created_at": iso_now(),
        "updated_at": iso_now(),
    }
    if manifest_payload is not None:
        frozen_manifest_payload = json.loads(_canonical_json(manifest_payload))
        journal["manifest_payload"] = frozen_manifest_payload
        journal["manifest_payload_digest"] = _sha256_bytes(
            _canonical_json(frozen_manifest_payload).encode("utf-8")
        )
        for field in (
            "audit_path",
            "canary_audit_path",
            "audit_sha256",
            "candidate_merge_digest",
            "canary_audit_sha256",
            "canary_candidate_merge_digest",
            "historical_values_adopted",
        ):
            journal[field] = manifest_payload.get(field)
    return _journal_with_target_digest(journal)


def _save_journal(path: Path, journal: Mapping[str, Any], *, phase: str | None = None, status: str | None = None) -> dict[str, Any]:
    updated = _journal_with_target_digest(journal)
    if phase is not None:
        updated["phase"] = phase
    if status is not None:
        updated["status"] = status
    updated["updated_at"] = iso_now()
    _atomic_json(path, updated)
    return updated


def _file_has_sha(path: Path, expected: str) -> bool:
    # Even read-only existence/SHA probes participate in recovery decisions.
    # Reject an existing reparse component before ``is_file``/open can follow
    # it; ``_sha256_file`` then performs the identity check across the read.
    target = _validate_no_reparse_components(path, label=f"SHA probe:{path}")
    return target.is_file() and bool(expected) and _sha256_file(target) == expected


def _remove_if_exists(path: Path) -> None:
    try:
        _safe_unlink(path, label=f"transaction temporary cleanup:{path}")
    except (OSError, RepairError) as exc:
        raise RepairError(f"cannot remove transaction temporary: {path}") from exc


def _applied_payload_from_journal(journal: Mapping[str, Any]) -> dict[str, Any]:
    plan = journal.get("plan")
    if not isinstance(plan, Mapping):
        raise RepairError("repair journal has no immutable plan")
    strict_mode = bool(plan.get("strict_source"))
    path_fn = _lexical_path if strict_mode else _resolve_path
    manifest_path = path_fn(str(journal.get("manifest_path") or plan.get("manifest_path") or ""))
    targets = [dict(item) for item in plan.get("targets") or []]
    records = {str(item.get("symbol")): item for item in journal.get("targets") or [] if isinstance(item, Mapping)}
    for target in targets:
        record = records.get(str(target.get("symbol")))
        if record is not None:
            target["quarantine_path"] = str(record.get("quarantine_path") or "")
            target["staged_path"] = str(record.get("staged_path") or "")
            target["post_sha256"] = str(record.get("replacement_sha256") or "")
            target["staged_sha256"] = str(record.get("replacement_sha256") or "")
    payload = _manifest_defaults(plan, mode="apply", manifest_path=manifest_path)
    payload.update({
        "status": "APPLIED",
        "completed_at": iso_now(),
        "network_called": not bool(plan.get("offline_repair")),
        "targets": targets,
        "journal_path": str(path_fn(str(journal.get("roots", {}).get("journal_path") or ""))),
    })
    source_payload = journal.get("manifest_payload") if isinstance(journal.get("manifest_payload"), Mapping) else {}
    for field in (
        "audit_sha256",
        "candidate_merge_digest",
        "canary_audit_sha256",
        "canary_candidate_merge_digest",
        "historical_values_adopted",
    ):
        if field in source_payload:
            payload[field] = source_payload[field]
    return payload


def _rollback_apply_journal(journal_path: Path, journal: Mapping[str, Any]) -> dict[str, Any]:
    """Restore all active files to their before-SHA without unlinking active."""
    embedded_plan = journal.get("plan")
    strict_mode = isinstance(embedded_plan, Mapping) and bool(embedded_plan.get("strict_source"))
    path_fn = _lexical_path if strict_mode else _resolve_path
    if strict_mode:
        strict_roots = _validate_recovery_canonical_roots(embedded_plan)
        if _lexical_path(journal_path) != strict_roots["journal_path"]:
            raise RepairError("strict apply recovery journal path is not canonical")
        _strict_validate_journal_records(journal, plan=embedded_plan, roots=strict_roots)
    working = dict(journal)
    records = [dict(item) for item in working.get("targets") or []]
    try:
        for record in reversed(records):
            active = path_fn(record["cache_path"])
            quarantine = path_fn(record["quarantine_path"])
            staged = path_fn(record.get("staged_path") or "")
            before = str(record.get("before_sha256") or "")
            if _file_has_sha(active, before):
                record["phase"] = "RESTORED"
            elif quarantine.is_file() and _file_has_sha(quarantine, before):
                _save_journal(journal_path, {**working, "targets": records}, phase="ROLLING_BACK", status="IN_PROGRESS")
                _safe_replace(
                    quarantine,
                    active,
                    expected_sha=before,
                    destination_root=active.parent,
                    label=f"apply recovery restore:{active.name}",
                )
                if not _file_has_sha(active, before):
                    raise RepairError(f"restored cache SHA mismatch: {active}")
                record["phase"] = "RESTORED"
            else:
                raise RepairError(f"cannot restore active cache from journal: {active}")
            _remove_if_exists(staged)
            working["targets"] = records
            working = _save_journal(journal_path, working, phase="ROLLING_BACK", status="IN_PROGRESS")
        working = _save_journal(journal_path, working, phase="ROLLED_BACK", status="FAILED")
        return working
    except Exception as exc:
        try:
            working["targets"] = records
            _save_journal(journal_path, working, phase="RECOVERY_REQUIRED", status="RECOVERY_REQUIRED")
        except Exception:
            pass
        raise RepairError(f"apply transaction recovery failed: {exc}") from exc


def _recover_apply_journal_unlocked(journal_path: Path, journal: Mapping[str, Any]) -> dict[str, Any]:
    if str(journal.get("status") or "").upper() in {"COMMITTED", "FAILED"} and str(journal.get("phase") or "").upper() != "RECOVERY_REQUIRED":
        return dict(journal)
    embedded_plan = journal.get("plan")
    strict_roots: dict[str, Path] | None = None
    strict_mode = isinstance(embedded_plan, Mapping) and bool(embedded_plan.get("strict_source"))
    path_fn = _lexical_path if strict_mode else _resolve_path
    if strict_mode:
        # This private recovery helper is also an operation boundary: callers
        # must not be able to reach the all-replaced branch with a forged
        # journal target set or a non-canonical manifest domain.
        strict_roots = _validate_recovery_canonical_roots(embedded_plan)
        if _lexical_path(journal_path) != strict_roots["journal_path"]:
            raise RepairError("strict apply recovery journal path is not canonical")
        _strict_validate_journal_records(journal, plan=embedded_plan, roots=strict_roots)
    records = [dict(item) for item in journal.get("targets") or []]
    all_replaced = bool(records) and all(
        _file_has_sha(path_fn(str(item.get("cache_path") or "")), str(item.get("replacement_sha256") or ""))
        and _file_has_sha(path_fn(str(item.get("quarantine_path") or "")), str(item.get("before_sha256") or ""))
        for item in records
    )
    if all_replaced:
        manifest_path = path_fn(str(journal.get("manifest_path") or ""))
        manifest_ok = False
        manifest_payload: Mapping[str, Any] | None = None

        def _validate_manifest_against_journal(candidate: Mapping[str, Any]) -> None:
            if strict_roots is None:
                if str(candidate.get("status") or "").upper() != "APPLIED" or str(candidate.get("plan_digest") or "") != str(journal.get("plan_digest") or ""):
                    raise RepairError("recovered apply manifest does not bind the journal")
                return
            if str(candidate.get("status") or "").upper() != "APPLIED":
                raise RepairError("strict recovered apply manifest is not APPLIED")
            target_by_symbol = _strict_validate_manifest_payload(
                candidate,
                embedded_plan,
                strict_roots,
                require_post_sha=True,
            )
            for record in records:
                symbol = str(record.get("symbol") or "")
                manifest_post = str(target_by_symbol[symbol].get("post_sha256") or "").lower()
                journal_post = _strict_sha256(record.get("replacement_sha256"), field=f"replacement_sha256:{symbol}")
                if manifest_post != journal_post:
                    raise RepairError(f"strict recovered manifest post SHA differs from journal: {symbol}")

        if manifest_path.is_file():
            try:
                existing = _load_json(manifest_path)
                if isinstance(existing, Mapping):
                    _validate_manifest_against_journal(existing)
                    manifest_payload = existing
                    manifest_ok = True
            except RepairError:
                manifest_ok = False
        if not manifest_ok:
            # The journal was validated above, so rebuilding from it is the
            # only trusted way to replace a malformed or stale manifest.
            rebuilt = _applied_payload_from_journal(journal)
            if strict_roots is not None:
                _validate_manifest_against_journal(rebuilt)
            manifest_payload = rebuilt
            _atomic_json(manifest_path, rebuilt)
        return _save_journal(journal_path, {**dict(journal), "targets": records}, phase="COMMITTED", status="COMMITTED")
    # A PREPARED journal may have no quarantine entries at all; removing the
    # staged files is sufficient.  A partial swap is restored atomically.
    return _rollback_apply_journal(journal_path, journal)


def _rollback_tmp_root(roots: Mapping[str, Path]) -> Path:
    return roots["staging_root"] / ".rollback" / uuid.uuid4().hex


def _offline_no_mutation_target(target: Mapping[str, Any]) -> bool:
    """Return whether an offline target has no transaction to roll back."""

    return (
        target.get("no_mutation_required") is True
        or str(target.get("mutation_status") or "") == "NO_MUTATION_REQUIRED"
        or str(target.get("classification") or "") == "clean_prior_topup"
    )


def _rollback_mutation_targets(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Select only targets that have a quarantined replacement to restore.

    The v4 offline manifest deliberately retains clean targets for audit, but
    those targets never receive staging/quarantine paths.  Rollback journals
    therefore contain only the mutation subset; legacy/non-offline manifests
    retain their historical all-target behavior.
    """

    embedded_plan = payload.get("plan") if isinstance(payload.get("plan"), Mapping) else {}
    targets = [dict(item) for item in payload.get("targets") or [] if isinstance(item, Mapping)]
    if _offline_plan_enabled(embedded_plan):
        return [target for target in targets if not _offline_no_mutation_target(target)]
    return targets


def _merge_rollback_manifest_targets(
    payload: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Merge rollback records by symbol while preserving clean v4 targets."""

    targets = [dict(item) for item in payload.get("targets") or [] if isinstance(item, Mapping)]
    target_symbols = [str(item.get("symbol") or "") for item in targets]
    if len(target_symbols) != len(set(target_symbols)) or not all(target_symbols):
        raise RepairError("rollback manifest targets must be unique and non-empty")
    expected_mutations = _rollback_mutation_targets(payload)
    expected_symbols = {str(item.get("symbol") or "") for item in expected_mutations}
    record_by_symbol: dict[str, Mapping[str, Any]] = {}
    for record in records:
        symbol = str(record.get("symbol") or "")
        if not symbol or symbol in record_by_symbol:
            raise RepairError("rollback journal target records must be unique and non-empty")
        record_by_symbol[symbol] = record
    if set(record_by_symbol) != expected_symbols:
        raise RepairError("rollback journal target symbols differ from manifest mutations")
    merged: list[dict[str, Any]] = []
    for target in targets:
        symbol = str(target.get("symbol") or "")
        record = record_by_symbol.get(symbol)
        if record is None:
            if not _offline_no_mutation_target(target) or not _offline_plan_enabled(
                payload.get("plan") if isinstance(payload.get("plan"), Mapping) else {}
            ):
                raise RepairError(f"rollback journal is missing target: {symbol}")
            # Clean offline targets were never swapped.  Leave every field
            # untouched, including their original/post SHA binding.
            merged.append(target)
            continue
        item = dict(target)
        item["rollback_sha256"] = str(record.get("before_sha256") or "")
        merged.append(item)
    return merged


def _new_rollback_journal(
    payload: Mapping[str, Any],
    *,
    manifest_path: Path,
    roots: Mapping[str, Path],
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    tmp_root = _rollback_tmp_root(roots)
    embedded_plan = payload.get("plan") if isinstance(payload.get("plan"), Mapping) else {}
    path_fn = _lexical_path if bool(embedded_plan.get("strict_source")) else _resolve_path
    rollback_targets = _rollback_mutation_targets(payload)
    for index, target in enumerate(rollback_targets):
        records.append({
            "symbol": str(target.get("symbol") or ""),
            "cache_path": str(path_fn(str(target.get("cache_path") or ""))),
            "before_sha256": str(target.get("original_sha256") or target.get("rollback_sha256") or ""),
            "replacement_sha256": str(target.get("post_sha256") or ""),
            "quarantine_path": str(path_fn(str(target.get("quarantine_path") or ""))),
            "staged_path": "",
            "rollback_tmp_path": str(tmp_root / f"{index:04d}.replacement"),
            "phase": "PLANNED",
        })
    return {
        "schema_version": REPAIR_JOURNAL_SCHEMA_VERSION,
        "operation": "rollback",
        "repair_policy": str(payload.get("repair_policy") or ""),
        "repair_policy_revision": str(payload.get("repair_policy_revision") or ""),
        "candidate_merge_revision": str(payload.get("candidate_merge_revision") or ""),
        "status": "PREPARED",
        "phase": "PREPARED",
        "manifest_path": str(manifest_path),
        "plan_digest": str(payload.get("plan_digest") or ""),
        "plan": dict(payload.get("plan") or {}),
        "manifest_payload": dict(payload),
        "manifest_payload_digest": _sha256_bytes(_canonical_json(payload).encode("utf-8")),
        "audit_path": payload.get("audit_path"),
        "canary_audit_path": payload.get("canary_audit_path"),
        "audit_sha256": payload.get("audit_sha256"),
        "candidate_merge_digest": payload.get("candidate_merge_digest"),
        "canary_audit_sha256": payload.get("canary_audit_sha256"),
        "canary_candidate_merge_digest": payload.get("canary_candidate_merge_digest"),
        "historical_values_adopted": payload.get("historical_values_adopted", 0),
        "rollback_tmp_root": str(tmp_root),
        "roots": {key: str(value) for key, value in roots.items()},
        "targets": records,
        "created_at": iso_now(),
        "updated_at": iso_now(),
        "target_records_digest": _journal_targets_digest(records),
        "targets_digest": _journal_targets_digest(records),
    }


def _strict_sha256(value: Any, *, field: str) -> str:
    text = str(value or "").lower()
    if len(text) != 64 or any(char not in "0123456789abcdef" for char in text):
        raise RepairError(f"strict journal {field} is not a SHA-256 digest")
    return text


def _validate_optional_audit_artifact(
    path: Path,
    *,
    status: str,
    plan_digest: str,
    expected_sha: str,
    expected_candidate_digest: str,
) -> None:
    """Validate an audit artifact when the transaction has persisted it.

    Dry-run and legacy test fixtures intentionally omit the audit files.  A
    production recovery must nevertheless reject a present artifact whose
    content no longer matches the manifest/journal bindings.
    """

    if not path.is_file():
        return
    artifact = _load_json(path)
    if not isinstance(artifact, Mapping) or str(artifact.get("status") or "") != status:
        raise RepairError(f"strict audit artifact status mismatch: {path}")
    if str(artifact.get("plan_digest") or "") != plan_digest:
        raise RepairError(f"strict audit artifact plan digest mismatch: {path}")
    if str(artifact.get("repair_policy") or "") != REPAIR_POLICY:
        raise RepairError(f"strict audit artifact policy mismatch: {path}")
    if str(artifact.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError(f"strict audit artifact policy revision mismatch: {path}")
    if str(artifact.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError(f"strict audit artifact candidate merge revision mismatch: {path}")
    declared_sha = _strict_sha256(artifact.get("audit_sha256"), field=f"audit_sha256:{path.name}")
    body = {key: value for key, value in artifact.items() if key != "audit_sha256"}
    if declared_sha != _sha256_bytes(_canonical_json(body).encode("utf-8")):
        raise RepairError(f"strict audit artifact content SHA mismatch: {path}")
    if declared_sha != expected_sha:
        raise RepairError(f"strict audit artifact SHA differs from manifest: {path}")
    if str(artifact.get("candidate_merge_digest") or "") != expected_candidate_digest:
        raise RepairError(f"strict audit candidate merge digest differs from manifest: {path}")
    if status == "APPLY_AUDIT" and ("fixed11_candidate_map" in artifact or "canary_fixed11_candidate_map" in artifact):
        fixed_map = artifact.get("fixed11_candidate_map")
        canary_map = artifact.get("canary_fixed11_candidate_map")
        if not isinstance(fixed_map, Mapping) or not isinstance(canary_map, Mapping) or _canonical_json(dict(fixed_map)) != _canonical_json(dict(canary_map)):
            raise RepairError(f"strict apply audit fixed11 candidate map mismatch: {path}")
    if int(artifact.get("historical_values_adopted") or 0) != 0:
        raise RepairError(f"strict audit artifact adopted historical values: {path}")


def _strict_expected_target_index(
    plan: Mapping[str, Any],
    roots: Mapping[str, Path],
    *,
    apply_only: bool = False,
) -> dict[str, dict[str, Any]]:
    """Rebuild immutable target identities from the embedded validated plan."""

    targets = [item for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    if apply_only and _offline_plan_enabled(plan):
        targets, _deferred = _offline_target_lists(plan)
    symbols = [str(item.get("symbol") or "") for item in targets]
    expected_count = int(plan.get("apply_target_count") or 0) if apply_only and _offline_plan_enabled(plan) else EXPECTED_INVALID_KLINE_COUNT
    if len(targets) != expected_count or len(set(symbols)) != len(symbols) or not all(symbols):
        raise RepairError(
            "strict journal embedded plan target set is not exactly "
            f"{expected_count} unique symbols"
        )
    level = str(plan.get("base_level") or "5M").upper()
    expected: dict[str, dict[str, Any]] = {}
    for target in targets:
        symbol = str(target.get("symbol") or "")
        # Recovery identity is lexical by design.  Calling ``resolve`` here
        # would allow an existing junction/symlink to redefine the
        # transaction domain before the reparse checks run.
        active = _lexical_path(cache_path_for_symbol(roots["cache_root"], symbol, level))
        declared_active = _lexical_path(str(target.get("cache_path") or ""))
        _validate_no_reparse_components(active, label=f"strict journal expected cache:{symbol}")
        _validate_no_reparse_components(declared_active, label=f"strict journal plan cache:{symbol}")
        if declared_active != active:
            raise RepairError(f"strict journal plan active path is not canonical: {symbol}")
        before = _strict_sha256(target.get("original_sha256"), field=f"before_sha256:{symbol}")
        quarantine = _lexical_path(roots["quarantine_root"] / level / f"{active.name}.{before}.bak")
        staging = _lexical_path(roots["staging_root"] / level / active.name)
        _validate_no_reparse_components(quarantine, label=f"strict journal expected quarantine:{symbol}")
        _validate_no_reparse_components(staging, label=f"strict journal expected staging:{symbol}")
        if roots["cache_root"] not in active.parents or roots["quarantine_root"] not in quarantine.parents or roots["staging_root"] not in staging.parents:
            raise RepairError(f"strict journal target path escapes a canonical root: {symbol}")
        expected[symbol] = {
            "symbol": symbol,
            "cache_path": active,
            "before_sha256": before,
            "quarantine_path": quarantine,
            "staged_path": staging,
        }
    return expected


def _strict_validate_manifest_payload(
    payload: Mapping[str, Any],
    plan: Mapping[str, Any],
    roots: Mapping[str, Path],
    *,
    require_post_sha: bool,
) -> dict[str, Mapping[str, Any]]:
    """Validate a manifest payload against the immutable plan before swaps."""

    if str(payload.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("strict manifest payload plan_digest mismatch")
    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("strict manifest plan policy revision is unsupported")
    if str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("strict manifest candidate merge revision is unsupported")
    if str(payload.get("repair_policy") or "") != REPAIR_POLICY or str(payload.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("strict manifest payload policy revision mismatch")
    if str(payload.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("strict manifest payload candidate merge revision mismatch")
    for field in ("audit_sha256", "candidate_merge_digest", "canary_audit_sha256", "canary_candidate_merge_digest"):
        _strict_sha256(payload.get(field), field=field)
    if int(payload.get("historical_values_adopted") or 0) != 0:
        raise RepairError("strict manifest payload adopted historical values")
    if "fixed11_candidate_map" in payload or "canary_fixed11_candidate_map" in payload:
        fixed_map = payload.get("fixed11_candidate_map")
        canary_map = payload.get("canary_fixed11_candidate_map")
        if not isinstance(fixed_map, Mapping) or not isinstance(canary_map, Mapping) or _canonical_json(dict(fixed_map)) != _canonical_json(dict(canary_map)):
            raise RepairError("strict manifest payload fixed11 candidate map mismatch")
    manifest_value = payload.get("manifest") or payload.get("manifest_path")
    if _lexical_path(str(manifest_value or "")) != roots["manifest_path"]:
        raise RepairError("strict manifest payload path is not canonical")
    if _lexical_path(str(payload.get("plan_path") or "")) != _lexical_path(_canonical_plan_path()):
        raise RepairError("strict manifest payload plan_path is not canonical")
    if _lexical_path(str(payload.get("canary_receipt_path") or "")) != _lexical_path(_canonical_canary_receipt_path()):
        raise RepairError("strict manifest payload canary receipt path is not canonical")
    if _lexical_path(str(payload.get("canary_audit_path") or "")) != _lexical_path(_canonical_canary_audit_path()):
        raise RepairError("strict manifest payload canary audit path is not canonical")
    if _lexical_path(str(payload.get("audit_path") or "")) != _lexical_path(_canonical_apply_audit_path()):
        raise RepairError("strict manifest payload audit path is not canonical")
    _validate_optional_audit_artifact(
        _canonical_canary_audit_path(),
        status="CANARY_AUDIT",
        plan_digest=str(plan.get("plan_digest") or ""),
        expected_sha=str(payload.get("canary_audit_sha256") or "").lower(),
        expected_candidate_digest=str(payload.get("canary_candidate_merge_digest") or ""),
    )
    _validate_optional_audit_artifact(
        _canonical_apply_audit_path(),
        status="APPLY_AUDIT",
        plan_digest=str(plan.get("plan_digest") or ""),
        expected_sha=str(payload.get("audit_sha256") or "").lower(),
        expected_candidate_digest=str(payload.get("candidate_merge_digest") or ""),
    )
    embedded_plan = payload.get("plan")
    if not isinstance(embedded_plan, Mapping) or _canonical_json(dict(embedded_plan)) != _canonical_json(dict(plan)):
        raise RepairError("strict manifest payload embedded plan differs from validated plan")
    declared_roots = payload.get("roots")
    if not isinstance(declared_roots, Mapping) or _canonical_json(dict(declared_roots)) != _canonical_json({key: str(value) for key, value in roots.items()}):
        raise RepairError("strict manifest payload roots differ from canonical roots")
    expected = _strict_expected_target_index(plan, roots)
    payload_targets = [item for item in payload.get("targets") or [] if isinstance(item, Mapping)]
    if len(payload_targets) != len(expected):
        raise RepairError("strict manifest payload target count differs from embedded plan")
    expected_order = [str(item.get("symbol") or "") for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    if [str(item.get("symbol") or "") for item in payload_targets] != expected_order:
        raise RepairError("strict manifest payload target order differs from embedded plan")
    by_symbol: dict[str, Mapping[str, Any]] = {}
    for item in payload_targets:
        symbol = str(item.get("symbol") or "")
        if symbol in by_symbol or symbol not in expected:
            raise RepairError("strict manifest payload target set differs from embedded plan")
        identity = expected[symbol]
        cache_path = _lexical_path(str(item.get("cache_path") or ""))
        _validate_no_reparse_components(cache_path, label=f"strict manifest payload cache:{symbol}")
        if cache_path != identity["cache_path"]:
            raise RepairError(f"strict manifest payload active path drift: {symbol}")
        if str(item.get("original_sha256") or "").lower() != identity["before_sha256"]:
            raise RepairError(f"strict manifest payload before SHA drift: {symbol}")
        no_mutation = (
            str(item.get("mutation_status") or "") == "NO_MUTATION_REQUIRED"
            or item.get("no_mutation_required") is True
            or str(item.get("classification") or "") == "clean_prior_topup"
        )
        if item.get("quarantine_path") not in (None, ""):
            quarantine_path = _lexical_path(str(item.get("quarantine_path")))
            _validate_no_reparse_components(quarantine_path, label=f"strict manifest payload quarantine:{symbol}")
            if quarantine_path != identity["quarantine_path"]:
                raise RepairError(f"strict manifest payload quarantine path drift: {symbol}")
        if require_post_sha and not no_mutation and item.get("quarantine_path") in (None, ""):
            raise RepairError(f"strict manifest payload quarantine path is missing: {symbol}")
        if item.get("staged_path") not in (None, ""):
            staged_path = _lexical_path(str(item.get("staged_path")))
            _validate_no_reparse_components(staged_path, label=f"strict manifest payload staging:{symbol}")
            if staged_path != identity["staged_path"]:
                raise RepairError(f"strict manifest payload staging path drift: {symbol}")
        if require_post_sha and not no_mutation and item.get("staged_path") in (None, ""):
            raise RepairError(f"strict manifest payload staging path is missing: {symbol}")
        if item.get("post_sha256") not in (None, ""):
            _strict_sha256(item.get("post_sha256"), field=f"post_sha256:{symbol}")
        elif require_post_sha and not no_mutation:
            raise RepairError(f"strict manifest payload post SHA is missing: {symbol}")
        if no_mutation:
            if item.get("quarantine_path") not in (None, "") or item.get("staged_path") not in (None, ""):
                raise RepairError(f"strict manifest payload clean target has transaction paths: {symbol}")
            if str(item.get("post_sha256") or "").lower() != identity["before_sha256"]:
                raise RepairError(f"strict manifest payload clean target post SHA drift: {symbol}")
        by_symbol[symbol] = item
    if set(by_symbol) != set(expected):
        raise RepairError("strict manifest payload target symbols differ from embedded plan")
    return by_symbol


def _strict_validate_journal_records(
    journal: Mapping[str, Any],
    *,
    plan: Mapping[str, Any],
    roots: Mapping[str, Path],
) -> list[dict[str, Any]]:
    """Fail closed on forged journal identities before any file operation."""

    operation = str(journal.get("operation") or "").lower()
    if operation not in {"apply", "rollback"}:
        raise RepairError("strict repair journal operation is unsupported")
    if str(journal.get("schema_version") or "") != REPAIR_JOURNAL_SCHEMA_VERSION:
        raise RepairError("strict repair journal schema is unsupported")
    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("strict repair journal policy revision is unsupported")
    if str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("strict repair journal candidate merge revision is unsupported")
    if str(journal.get("repair_policy") or "") != REPAIR_POLICY or str(journal.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("strict repair journal policy revision mismatch")
    if str(journal.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("strict repair journal candidate merge revision mismatch")
    if _lexical_path(str(journal.get("manifest_path") or "")) != roots["manifest_path"]:
        raise RepairError("strict repair journal manifest path is not canonical")
    raw_records = journal.get("targets")
    if not isinstance(raw_records, list) or not raw_records or not all(isinstance(item, Mapping) for item in raw_records):
        raise RepairError("strict repair journal target records are malformed")
    records = [dict(item) for item in raw_records]
    expected = _strict_expected_target_index(plan, roots, apply_only=True)
    journal_targets = (
        _offline_target_lists(plan)[0]
        if _offline_plan_enabled(plan)
        else [item for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    )
    expected_symbols = [str(item.get("symbol") or "") for item in journal_targets]
    record_symbols = [str(item.get("symbol") or "") for item in records]
    if record_symbols != expected_symbols:
        raise RepairError("strict repair journal target symbols/order differ from embedded plan")
    declared_digest = str(journal.get("target_records_digest") or "")
    declared_alias = str(journal.get("targets_digest") or "")
    computed_digest = _journal_targets_digest(records)
    if not declared_digest or not declared_alias or declared_digest != computed_digest or declared_alias != computed_digest:
        raise RepairError("strict repair journal target records digest mismatch")
    payload = journal.get("manifest_payload")
    payload_targets: dict[str, Mapping[str, Any]] = {}
    if not isinstance(payload, Mapping):
        raise RepairError("strict repair journal manifest_payload is missing")
    declared_payload_digest = str(journal.get("manifest_payload_digest") or "")
    actual_payload_digest = _sha256_bytes(_canonical_json(dict(payload)).encode("utf-8"))
    if not declared_payload_digest or declared_payload_digest != actual_payload_digest:
        raise RepairError("strict repair journal manifest_payload digest mismatch")
    for field in ("audit_path", "canary_audit_path"):
        journal_path_value = _lexical_path(str(journal.get(field) or ""))
        payload_path_value = _lexical_path(str(payload.get(field) or ""))
        _validate_no_reparse_components(journal_path_value, label=f"strict journal {field}")
        _validate_no_reparse_components(payload_path_value, label=f"strict journal payload {field}")
        if journal_path_value != payload_path_value:
            raise RepairError(f"strict repair journal {field} differs from manifest payload")
    for field in ("audit_sha256", "candidate_merge_digest", "canary_audit_sha256", "canary_candidate_merge_digest"):
        journal_value = _strict_sha256(journal.get(field), field=f"journal_{field}")
        payload_value = _strict_sha256(payload.get(field), field=field)
        if journal_value != payload_value:
            raise RepairError(f"strict repair journal {field} differs from manifest payload")
    if int(journal.get("historical_values_adopted") or 0) != 0:
        raise RepairError("strict repair journal adopted historical values")
    payload_targets = _strict_validate_manifest_payload(
        payload,
        plan,
        roots,
        require_post_sha=True,
    )
    rollback_tmp_root: Path | None = None
    if operation == "rollback":
        rollback_tmp_root = _lexical_path(str(journal.get("rollback_tmp_root") or ""))
        _validate_no_reparse_components(rollback_tmp_root, label="strict rollback temporary root")
        rollback_parent = _lexical_path(roots["staging_root"] / ".rollback")
        if rollback_tmp_root.parent != rollback_parent:
            raise RepairError("strict rollback temporary root escapes staging root")
        try:
            uuid.UUID(rollback_tmp_root.name)
        except (ValueError, AttributeError):
            raise RepairError("strict rollback temporary root is not a UUID")
    for index, record in enumerate(records):
        symbol = str(record.get("symbol") or "")
        identity = expected[symbol]
        record_cache = _lexical_path(str(record.get("cache_path") or ""))
        _validate_no_reparse_components(record_cache, label=f"strict journal cache:{symbol}")
        if record_cache != identity["cache_path"]:
            raise RepairError(f"strict journal active path drift: {symbol}")
        if str(record.get("before_sha256") or "").lower() != identity["before_sha256"]:
            raise RepairError(f"strict journal before SHA drift: {symbol}")
        record_quarantine = _lexical_path(str(record.get("quarantine_path") or ""))
        _validate_no_reparse_components(record_quarantine, label=f"strict journal quarantine:{symbol}")
        if record_quarantine != identity["quarantine_path"]:
            raise RepairError(f"strict journal quarantine path drift: {symbol}")
        expected_staged = identity["staged_path"] if operation == "apply" else None
        if operation == "apply":
            record_staged = _lexical_path(str(record.get("staged_path") or ""))
            _validate_no_reparse_components(record_staged, label=f"strict journal staging:{symbol}")
            if record_staged != expected_staged:
                raise RepairError(f"strict journal staging path drift: {symbol}")
        elif str(record.get("staged_path") or ""):
            raise RepairError(f"strict rollback journal has an unexpected staged path: {symbol}")
        payload_target = payload_targets[symbol]
        replacement = _strict_sha256(record.get("replacement_sha256"), field=f"replacement_sha256:{symbol}")
        declared_post = str(payload_target.get("post_sha256") or "").lower()
        if replacement != declared_post:
            raise RepairError(f"strict journal replacement SHA drift: {symbol}")
        declared_tmp = str(record.get("rollback_tmp_path") or "")
        if operation == "apply":
            if declared_tmp:
                raise RepairError(f"strict apply journal has an unexpected rollback temporary path: {symbol}")
        else:
            expected_tmp = _lexical_path(rollback_tmp_root / f"{index:04d}.replacement")
            declared_tmp_path = _lexical_path(declared_tmp)
            _validate_no_reparse_components(declared_tmp_path, label=f"strict rollback temporary:{symbol}")
            if declared_tmp_path != expected_tmp:
                raise RepairError(f"strict journal rollback temporary path drift: {symbol}")
    if operation == "rollback" and str(journal.get("status") or "").upper() not in {"COMMITTED", "FAILED"}:
        if not roots["manifest_path"].is_file():
            raise RepairError("strict rollback manifest is missing before recovery")
        current_manifest = _load_json(roots["manifest_path"])
        if not isinstance(current_manifest, Mapping):
            raise RepairError("strict rollback journal manifest_payload differs from canonical manifest")
        if _canonical_json(dict(current_manifest)) != _canonical_json(dict(payload)):
            if str(current_manifest.get("status") or "").upper() != "ROLLED_BACK":
                raise RepairError("strict rollback journal manifest_payload differs from canonical manifest")
            _strict_validate_manifest_payload(current_manifest, plan, roots, require_post_sha=True)
    return records


def _normalize_exact_legacy_apply_manifest_payload(
    journal: Mapping[str, Any],
    plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Normalize the one known pre-freeze apply-journal drift in memory.

    The legacy journal shared nested manifest target dictionaries with the
    apply transaction records.  Once a mutation was replaced, that aliasing
    changed only ``active_post_sha256`` in the embedded payload while the
    declared payload digest still described the pre-swap payload.  Recovery
    may clear exactly those fields, and only when the resulting full payload
    digest matches the original declaration.  No journal file is written here.
    """

    payload = journal.get("manifest_payload")
    declared_digest = str(journal.get("manifest_payload_digest") or "")
    if not isinstance(payload, Mapping) or not declared_digest:
        raise RepairError("strict recovery journal manifest_payload digest is unavailable")
    actual_digest = _sha256_bytes(_canonical_json(dict(payload)).encode("utf-8"))
    if actual_digest == declared_digest:
        return dict(journal)

    if str(journal.get("operation") or "").lower() != "apply":
        raise RepairError("strict recovery manifest payload digest mismatch")
    if not _offline_plan_enabled(plan):
        raise RepairError("strict recovery manifest payload digest mismatch")
    if str(payload.get("status") or "").upper() != "APPLYING":
        raise RepairError("strict recovery manifest payload digest mismatch")

    raw_payload_targets = payload.get("targets")
    raw_records = journal.get("targets")
    if (
        not isinstance(raw_payload_targets, list)
        or not all(isinstance(item, Mapping) for item in raw_payload_targets)
        or not isinstance(raw_records, list)
        or not all(isinstance(item, Mapping) for item in raw_records)
    ):
        raise RepairError("strict recovery manifest payload digest mismatch")

    mutation_targets, _deferred_targets = _offline_target_lists(plan)
    mutation_symbols = {str(item.get("symbol") or "") for item in mutation_targets}
    record_by_symbol: dict[str, Mapping[str, Any]] = {}
    for record in raw_records:
        symbol = str(record.get("symbol") or "")
        if not symbol or symbol in record_by_symbol:
            raise RepairError("strict recovery manifest payload digest mismatch")
        record_by_symbol[symbol] = record

    frozen_payload = json.loads(_canonical_json(dict(payload)))
    frozen_targets = frozen_payload.get("targets") if isinstance(frozen_payload, Mapping) else None
    if not isinstance(frozen_targets, list) or not all(isinstance(item, Mapping) for item in frozen_targets):
        raise RepairError("strict recovery manifest payload digest mismatch")

    normalized_any = False
    seen_symbols: set[str] = set()
    for target in frozen_targets:
        symbol = str(target.get("symbol") or "")
        if not symbol or symbol in seen_symbols:
            raise RepairError("strict recovery manifest payload digest mismatch")
        seen_symbols.add(symbol)
        active_post = target.get("active_post_sha256")
        if symbol not in mutation_symbols or active_post in (None, ""):
            continue
        record = record_by_symbol.get(symbol)
        replacement = str(record.get("replacement_sha256") or "") if record else ""
        if (
            record is None
            or str(record.get("phase") or "").upper() != "REPLACED"
            or not replacement
            or str(active_post) != replacement
        ):
            raise RepairError("strict recovery manifest payload digest mismatch")
        target["active_post_sha256"] = ""
        normalized_any = True

    normalized_digest = _sha256_bytes(_canonical_json(frozen_payload).encode("utf-8"))
    if not normalized_any or normalized_digest != declared_digest:
        raise RepairError("strict recovery manifest payload digest mismatch")
    updated = dict(journal)
    updated["manifest_payload"] = frozen_payload
    return updated


def _validate_recovery_only_journal(
    journal_path: str | Path,
    *,
    lock_path: str | Path | None = None,
) -> tuple[Path, dict[str, Any], dict[str, Path]]:
    """Validate a strict journal without source/calendar/live authorization.

    This is intentionally narrower than ``_validate_strict_apply_plan``.  It
    is the only validator allowed to run before recovery of a partial swap;
    fresh source and live checks happen only after recovery if a new apply is
    still required.
    """

    path = _lexical_path(journal_path)
    _validate_no_reparse_components(path, label="recovery journal")
    if not path.is_file():
        raise RepairError("recovery journal is missing")
    journal = _load_json(path)
    if not isinstance(journal, Mapping):
        raise RepairError("repair journal must be an object")
    if str(journal.get("schema_version") or "") != REPAIR_JOURNAL_SCHEMA_VERSION:
        raise RepairError("repair journal schema is unsupported")
    plan = journal.get("plan")
    if not isinstance(plan, Mapping):
        raise RepairError("repair journal lacks its immutable plan")
    roots = _validate_recovery_canonical_roots(plan)
    if str(journal.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("repair journal/plan digest mismatch")
    if _lexical_path(journal.get("manifest_path") or "") != roots["manifest_path"]:
        raise RepairError("strict recovery journal manifest path is not canonical")
    declared_roots = journal.get("roots")
    if not isinstance(declared_roots, Mapping):
        raise RepairError("strict recovery journal lacks canonical roots")
    if set(declared_roots) != set(roots):
        raise RepairError("strict recovery journal roots are incomplete")
    for name, expected_path in roots.items():
        value = declared_roots.get(name)
        if value in (None, ""):
            raise RepairError(f"strict recovery journal root is missing: {name}")
        _validate_no_reparse_components(value, label=f"recovery journal roots.{name}")
        if _lexical_path(value) != expected_path:
            raise RepairError(f"strict recovery journal root is not canonical: {name}")
    supplied_lock = _lexical_path(lock_path) if lock_path is not None else roots["lock_path"]
    if supplied_lock != roots["lock_path"]:
        raise RepairError("strict recovery journal lock is not the production state lock")
    journal = _normalize_exact_legacy_apply_manifest_payload(journal, plan)
    _strict_validate_journal_records(journal, plan=plan, roots=roots)
    return path, dict(journal), roots


def _reverse_rollback_journal(journal_path: Path, journal: Mapping[str, Any]) -> dict[str, Any]:
    embedded_plan = journal.get("plan")
    strict_mode = isinstance(embedded_plan, Mapping) and bool(embedded_plan.get("strict_source"))
    path_fn = _lexical_path if strict_mode else _resolve_path
    if strict_mode:
        strict_roots = _validate_recovery_canonical_roots(embedded_plan)
        if _lexical_path(journal_path) != strict_roots["journal_path"]:
            raise RepairError("strict rollback reversal journal path is not canonical")
        _strict_validate_journal_records(journal, plan=embedded_plan, roots=strict_roots)
    working = dict(journal)
    records = [dict(item) for item in working.get("targets") or []]
    try:
        for record in reversed(records):
            active = path_fn(record["cache_path"])
            quarantine = path_fn(record["quarantine_path"])
            tmp = path_fn(record.get("rollback_tmp_path") or "")
            before = str(record.get("before_sha256") or "")
            replacement = str(record.get("replacement_sha256") or "")
            if _file_has_sha(active, replacement) and _file_has_sha(quarantine, before):
                record["phase"] = "PLANNED"
            elif _file_has_sha(active, before) and tmp.is_file() and _file_has_sha(tmp, replacement):
                _safe_replace(
                    active,
                    quarantine,
                    expected_sha=before,
                    destination_root=quarantine.parent,
                    label=f"rollback reversal quarantine:{active.name}",
                )
                _safe_replace(
                    tmp,
                    active,
                    expected_sha=replacement,
                    destination_root=active.parent,
                    label=f"rollback reversal restore:{active.name}",
                )
                if not (_file_has_sha(active, replacement) and _file_has_sha(quarantine, before)):
                    raise RepairError(f"rollback reversal SHA mismatch: {active}")
                record["phase"] = "PLANNED"
            elif _file_has_sha(quarantine, before) and tmp.is_file() and not active.exists():
                _safe_replace(
                    tmp,
                    active,
                    expected_sha=replacement,
                    destination_root=active.parent,
                    label=f"rollback reversal restore:{active.name}",
                )
                record["phase"] = "PLANNED"
            elif _file_has_sha(active, replacement) and not quarantine.exists() and tmp.is_file():
                _safe_replace(
                    tmp,
                    quarantine,
                    expected_sha=replacement,
                    destination_root=quarantine.parent,
                    label=f"rollback reversal quarantine:{active.name}",
                )
                record["phase"] = "PLANNED"
            else:
                raise RepairError(f"cannot reverse rollback transaction: {active}")
            working["targets"] = records
            working = _save_journal(journal_path, working, phase="REVERSING", status="IN_PROGRESS")
        return _save_journal(journal_path, working, phase="REVERSED", status="FAILED")
    except Exception as exc:
        try:
            _save_journal(journal_path, {**working, "targets": records}, phase="RECOVERY_REQUIRED", status="RECOVERY_REQUIRED")
        except Exception:
            pass
        raise RepairError(f"rollback transaction reversal failed: {exc}") from exc


def _recover_rollback_journal_unlocked(journal_path: Path, journal: Mapping[str, Any]) -> dict[str, Any]:
    if str(journal.get("status") or "").upper() == "COMMITTED":
        return dict(journal)
    embedded_plan = journal.get("plan")
    strict_mode = isinstance(embedded_plan, Mapping) and bool(embedded_plan.get("strict_source"))
    path_fn = _lexical_path if strict_mode else _resolve_path
    records = [dict(item) for item in journal.get("targets") or []]
    all_old = bool(records) and all(_file_has_sha(path_fn(str(item.get("cache_path") or "")), str(item.get("before_sha256") or "")) for item in records)
    manifest_path = path_fn(str(journal.get("manifest_path") or ""))
    if all_old:
        payload = dict(journal.get("manifest_payload") or {})
        if payload:
            payload["status"] = "ROLLED_BACK"
            payload["rolled_back_at"] = iso_now()
            payload["targets"] = _merge_rollback_manifest_targets(payload, records)
            _atomic_json(manifest_path, payload)
        for item in records:
            _remove_if_exists(path_fn(item.get("rollback_tmp_path") or ""))
        return _save_journal(journal_path, {**dict(journal), "targets": records}, phase="COMMITTED", status="COMMITTED")
    # Complete forward restoration where possible.  If it is not possible,
    # reverse already-restored targets and leave APPLIED as the truthful state.
    try:
        for item in records:
            active = path_fn(item["cache_path"])
            quarantine = path_fn(item["quarantine_path"])
            tmp = path_fn(item.get("rollback_tmp_path") or "")
            before = str(item.get("before_sha256") or "")
            replacement = str(item.get("replacement_sha256") or "")
            if _file_has_sha(active, before):
                continue
            if _file_has_sha(active, replacement) and _file_has_sha(quarantine, before):
                _save_journal(journal_path, {**dict(journal), "targets": records}, phase="RESTORING", status="IN_PROGRESS")
                tmp.parent.mkdir(parents=True, exist_ok=True)
                _safe_replace(
                    active,
                    tmp,
                    expected_sha=replacement,
                    destination_root=tmp.parent,
                    label=f"rollback recovery temporary:{active.name}",
                )
                item["phase"] = "ACTIVE_MOVED"
                _save_journal(journal_path, {**dict(journal), "targets": records}, phase="RESTORING", status="IN_PROGRESS")
                _safe_replace(
                    quarantine,
                    active,
                    expected_sha=before,
                    destination_root=active.parent,
                    label=f"rollback recovery restore:{active.name}",
                )
                if not _file_has_sha(active, before):
                    raise RepairError(f"rollback recovery SHA mismatch: {active}")
                item["phase"] = "RESTORED"
            elif not active.exists() and _file_has_sha(quarantine, before) and _file_has_sha(tmp, replacement):
                _safe_replace(
                    quarantine,
                    active,
                    expected_sha=before,
                    destination_root=active.parent,
                    label=f"rollback recovery restore:{active.name}",
                )
                item["phase"] = "RESTORED"
            else:
                raise RepairError(f"rollback recovery cannot classify target: {active}")
        working = {**dict(journal), "targets": records}
        return _recover_rollback_journal_unlocked(journal_path, working)
    except Exception as exc:
        try:
            _reverse_rollback_journal(journal_path, {**dict(journal), "targets": records})
        except Exception:
            pass
        raise RepairError(f"rollback journal requires recovery: {exc}") from exc


def recover_repair_journal(
    journal_path: str | Path,
    *,
    lock_path: str | Path | None = None,
    lock_held: bool = False,
) -> dict[str, Any] | None:
    """Recover an interrupted apply/rollback transaction under the common lock."""
    if not lock_held:
        # Never validate a mutable journal outside its transaction lock.  The
        # caller may supply an isolated non-strict lock; strict production
        # recovery is independently anchored to the canonical lock path.
        entry_lock = _lexical_path(lock_path or CLI_CANONICAL_LOCK)
        _validate_no_reparse_components(entry_lock, label="repair recovery lock")
        with RunLock(entry_lock):
            return recover_repair_journal(
                journal_path,
                lock_path=entry_lock,
                lock_held=True,
            )
    path = _lexical_path(journal_path)
    _validate_no_reparse_components(path, label="repair journal")
    if not path.is_file():
        return None
    journal = _load_json(path)
    if not isinstance(journal, Mapping):
        raise RepairError("repair journal must be an object")
    if str(journal.get("schema_version") or "") != REPAIR_JOURNAL_SCHEMA_VERSION:
        raise RepairError("repair journal schema is unsupported")
    plan = journal.get("plan")
    if not isinstance(plan, Mapping):
        raise RepairError("repair journal lacks its immutable plan")
    _validate_plan_digest(plan)
    if str(journal.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("repair journal/plan digest mismatch")
    strict = bool(plan.get("strict_source"))
    if strict:
        # Recovery is deliberately source-independent.  The source run and
        # calendar may be archived or replaced after the original apply;
        # only the embedded plan/journal topology and file state are needed to
        # finish or roll back the interrupted transaction.
        path, journal, strict_roots = _validate_recovery_only_journal(
            path,
            lock_path=lock_path,
        )
        effective_lock = strict_roots["lock_path"]
    else:
        strict_roots = None
        roots = journal.get("roots") if isinstance(journal.get("roots"), Mapping) else {}
        effective_lock = _resolve_path(lock_path or roots.get("lock_path") or DEFAULT_STATE_ROOT / "a_share_daily_scan.lock")
    def _recover() -> dict[str, Any]:
        operation = str(journal.get("operation") or "").lower()
        if operation == "apply":
            return _recover_apply_journal_unlocked(path, journal)
        if operation == "rollback":
            return _recover_rollback_journal_unlocked(path, journal)
        raise RepairError(f"unknown repair journal operation: {operation}")
    if lock_held:
        return _recover()
    with RunLock(effective_lock):
        return _recover()


def _ensure_target_shas(plan: Mapping[str, Any]) -> None:
    for target in plan.get("targets") or []:
        path = _resolve_path(str(target.get("cache_path") or ""))
        expected = str(target.get("original_sha256") or "")
        if not _file_has_sha(path, expected):
            raise RepairError(f"source_cache_sha_drift: {path}")


def _ensure_source_authorization_shas(plan: Mapping[str, Any]) -> None:
    """Reject apply when any authorized source artifact has changed since planning.

    The dry-run plan binds the failed source run to the exact bytes used for
    authorization.  Applying a stale plan would otherwise allow a source
    manifest/result to be replaced after review, so every referenced artifact
    is re-hashed immediately before any network fetch or cache swap.
    """
    authorization = plan.get("source_authorization")
    if not isinstance(authorization, Mapping):
        return
    for path_key, sha_key in (
        ("manifest_path", "manifest_sha256"),
        ("child_error_path", "child_error_sha256"),
        ("blocked_diagnostics_path", "blocked_diagnostics_sha256"),
        ("scan_results_path", "scan_results_sha256"),
    ):
        path_value = authorization.get(path_key)
        expected = str(authorization.get(sha_key) or "").strip().lower()
        if not path_value or len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
            raise RepairError(f"source authorization artifact metadata invalid: {path_key}")
        path = _resolve_path(str(path_value))
        if not _file_has_sha(path, expected):
            raise RepairError(f"source authorization artifact drift: {path_key}")


def _reauthorize_source_for_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Rebuild source authorization immediately before canary/apply.

    A plan is a review artifact, not an authority.  Re-reading the terminal
    run and comparing every bound field prevents an attacker from replacing a
    source directory and re-signing only the plan digest (or from editing the
    target list while leaving the old plan otherwise intact).
    """

    source_run = str(plan.get("source_run") or "").strip()
    expected = plan.get("source_authorization")
    if not source_run or not isinstance(expected, Mapping):
        raise RepairError("strict repair plan lacks source authorization input")
    fresh = authorize_source_run(source_run)
    expected_bound = {
        key: value
        for key, value in expected.items()
        if key not in {"manifest", "rows", "source_authorization_digest"}
    }
    fresh_bound = {
        key: value
        for key, value in fresh.items()
        if key not in {"manifest", "rows", "source_authorization_digest"}
    }
    if _canonical_json(expected_bound) != _canonical_json(fresh_bound):
        raise RepairError("source authorization changed since plan creation")
    declared_auth_digest = str(plan.get("source_authorization_digest") or "").strip().lower()
    fresh_auth_digest = _source_authorization_digest(fresh_bound)
    if declared_auth_digest and declared_auth_digest != fresh_auth_digest:
        raise RepairError("source authorization digest differs from plan")
    if str(expected.get("source_authorization_digest") or "").strip():
        if str(expected.get("source_authorization_digest")).lower() != fresh_auth_digest:
            raise RepairError("source authorization nested digest differs from plan")
    targets = [item for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    target_symbols = {str(item.get("symbol") or "") for item in targets}
    fresh_symbols = set(dict(fresh.get("source_sha_by_symbol") or {}))
    if target_symbols != fresh_symbols:
        raise RepairError("source authorization target set changed since plan creation")
    for item in targets:
        symbol = str(item.get("symbol") or "")
        source_sha = str(item.get("source_inventory_sha256") or "").lower()
        fresh_sha = str(dict(fresh.get("source_sha_by_symbol") or {}).get(symbol) or "").lower()
        if not source_sha or source_sha != fresh_sha:
            raise RepairError(f"source authorization target SHA changed: {symbol}")
    fresh_targets = select_invalid_kline_targets(
        source_run,
        expected_count=int(dict(fresh.get("counts") or {}).get("invalid_kline_count") or 0),
    )
    fresh_by_symbol = {str(item.get("symbol") or ""): item for item in fresh_targets}
    if set(fresh_by_symbol) != target_symbols:
        raise RepairError("source invalid target rows changed since plan creation")
    for item in targets:
        symbol = str(item.get("symbol") or "")
        current = fresh_by_symbol[symbol]
        for key in ("failure_code", "failure_class", "reason", "source_result"):
            if _canonical_json(item.get(key)) != _canonical_json(current.get(key)):
                raise RepairError(f"source target field changed since plan creation: {symbol}:{key}")
        expected_cache = cache_path_for_symbol(
            _lexical_path(str(plan.get("cache_root") or "")),
            symbol,
            str(plan.get("base_level") or "5M"),
        )
        if _lexical_path(str(item.get("cache_path") or "")) != _lexical_path(expected_cache):
            raise RepairError(f"strict target cache path is not canonical for symbol: {symbol}")
    return fresh


def _validate_live_strict_targets(
    plan: Mapping[str, Any],
    fresh_authorization: Mapping[str, Any],
    *,
    roots: Mapping[str, Path],
    cutoff_dt: datetime,
) -> None:
    """Recompute all 381 live target identities and trusted cache views."""

    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    if len(targets) != EXPECTED_INVALID_KLINE_COUNT:
        raise RepairError("strict production target_count must equal 381")
    symbols = [str(item.get("symbol") or "") for item in targets]
    if len(set(symbols)) != len(symbols) or not all(symbols):
        raise RepairError("strict production targets must be unique and non-empty")
    fresh_sha = {str(key): str(value).lower() for key, value in dict(fresh_authorization.get("source_sha_by_symbol") or {}).items()}
    if set(symbols) != set(fresh_sha):
        raise RepairError("strict production live target set differs from source authorization")
    calendar = TradingCalendar(str(DEFAULT_CALENDAR))
    level = str(plan.get("base_level") or "5M").upper()
    computed_removed: list[dict[str, Any]] = []
    computed_counts: dict[str, int] = {}
    earliest: datetime | None = None
    for target in targets:
        symbol = str(target.get("symbol") or "")
        expected_path = _lexical_path(cache_path_for_symbol(roots["cache_root"], symbol, level))
        if _lexical_path(str(target.get("cache_path") or "")) != expected_path:
            raise RepairError(f"strict target cache path drift: {symbol}")
        if not expected_path.is_file():
            raise RepairError(f"strict target cache is missing: {symbol}")
        actual_sha = _sha256_file(expected_path)
        declared_sha = str(target.get("original_sha256") or "").lower()
        if actual_sha != declared_sha or actual_sha != fresh_sha.get(symbol):
            raise RepairError(f"strict live/original/source inventory SHA mismatch: {symbol}")
        rows = _raw_cache_rows(expected_path)
        view = _trusted_cache_view(
            rows,
            base_level=level,
            cutoff_dt=cutoff_dt,
            calendar=calendar,
            symbol=symbol,
            source_sha256=actual_sha,
            expected_removed=target.get("removed_legacy_13_00") or [],
        )
        if list(target.get("trusted_canonical_timestamps") or []) != list(view["timestamps"]):
            raise RepairError(f"strict trusted canonical timestamps drift: {symbol}")
        if int(target.get("trusted_canonical_timestamp_count") or 0) != len(view["timestamps"]):
            raise RepairError(f"strict trusted canonical timestamp count drift: {symbol}")
        expected_ts_sha = _sha256_bytes(_canonical_json(view["timestamps"]).encode("utf-8"))
        if str(target.get("trusted_canonical_timestamps_sha256") or "").lower() != expected_ts_sha:
            raise RepairError(f"strict trusted canonical timestamp SHA drift: {symbol}")
        classification = classify_repair_target(expected_path)
        if classification != str(target.get("classification") or ""):
            raise RepairError(f"strict target classification drift: {symbol}")
        computed_counts[classification] = computed_counts.get(classification, 0) + 1
        computed_removed.extend(view["removed_legacy_13_00"])
        earliest = view["earliest"] if earliest is None else min(earliest, view["earliest"])
    if computed_counts != {
        "legacy_sentinel": DEFAULT_LEGACY_SENTINEL_COUNT,
        "clean_prior_topup": DEFAULT_CLEAN_PRIOR_TOPUP_COUNT,
    }:
        raise RepairError(f"strict target classification counts are not 373/8/0: {computed_counts}")
    if _canonical_json(dict(plan.get("classification_counts") or {})) != _canonical_json(computed_counts):
        raise RepairError("strict plan classification_counts differs from live recomputation")
    if int(plan.get("target_count") or 0) != EXPECTED_INVALID_KLINE_COUNT:
        raise RepairError("strict plan target_count differs from live recomputation")
    if int(plan.get("source_authorized_target_count") or 0) != EXPECTED_INVALID_KLINE_COUNT or int(plan.get("source_authorized_count") or 0) != EXPECTED_INVALID_KLINE_COUNT:
        raise RepairError("strict source authorization target count differs from live recomputation")
    if int(plan.get("apply_target_count") or 0) != DEFAULT_LEGACY_SENTINEL_COUNT:
        raise RepairError("strict offline apply_target_count differs from live recomputation")
    if int(plan.get("deferred_clean_target_count") or 0) != DEFAULT_CLEAN_PRIOR_TOPUP_COUNT:
        raise RepairError("strict offline deferred_clean_target_count differs from live recomputation")
    apply_targets, deferred_targets = _offline_target_lists(plan)
    if [str(item.get("symbol") or "") for item in apply_targets] != list(plan.get("apply_targets") or []):
        raise RepairError("strict offline apply_targets order differs from live plan")
    if [str(item.get("symbol") or "") for item in deferred_targets] != list(plan.get("deferred_clean_targets") or []):
        raise RepairError("strict offline deferred_clean_targets order differs from live plan")
    if any(str(item.get("mutation_status") or "") != "MUTATE_SENTINEL_OFFLINE" or item.get("apply_required") is not True for item in apply_targets):
        raise RepairError("strict offline mutation target metadata is invalid")
    if any(str(item.get("mutation_status") or "") != "NO_MUTATION_REQUIRED" or item.get("no_mutation_required") is not True for item in deferred_targets):
        raise RepairError("strict offline deferred target metadata is invalid")
    declared_summary = plan.get("removed_legacy_13_00")
    computed_summary = {
        "file_count": len({str(item.get("symbol") or "") for item in computed_removed}),
        "row_count": len(computed_removed),
        "records": computed_removed,
    }
    if not isinstance(declared_summary, Mapping) or _canonical_json(declared_summary) != _canonical_json(computed_summary):
        raise RepairError("strict legacy 13:00 removal summary drift")
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    if earliest is None or str(window.get("start_dt") or "") != earliest.isoformat():
        raise RepairError("strict plan window start differs from live trusted cache")


def _validate_recovery_canonical_roots(
    plan: Mapping[str, Any],
    *,
    require_targets: bool = True,
) -> dict[str, Path]:
    """Validate only immutable recovery topology, never source/live state.

    Recovery must remain reachable when the source archive or trading calendar
    has changed since the original plan.  This guard therefore checks the
    embedded plan schema/digest, canonical lexical roots and reparse state,
    but deliberately does not authorize the source run or hash live targets.
    """

    if str(plan.get("schema_version") or "") != REPAIR_PLAN_SCHEMA_VERSION:
        raise RepairError("recovery requires repair plan schema v4")
    if plan.get("strict_source") is not True:
        raise RepairError("strict recovery requires strict_source=true")
    _validate_plan_digest(plan)
    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("strict recovery policy revision is unsupported")
    if str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("strict recovery candidate merge revision is unsupported")

    expected = {
        "cache_root": _lexical_path(CLI_CANONICAL_CACHE_ROOT),
        "staging_root": _lexical_path(CLI_CANONICAL_STAGING_ROOT),
        "quarantine_root": _lexical_path(CLI_CANONICAL_QUARANTINE_ROOT),
        "manifest_path": _lexical_path(CLI_CANONICAL_MANIFEST),
        "journal_path": _lexical_path(CLI_CANONICAL_JOURNAL),
        "lock_path": _lexical_path(CLI_CANONICAL_LOCK),
    }
    manifest_lexical = _lexical_path(CLI_CANONICAL_MANIFEST)
    journal_lexical = _lexical_path(CLI_CANONICAL_JOURNAL)
    canonical_values = {
        **expected,
        "state_root": _lexical_path(CLI_CANONICAL_STATE_ROOT),
        "calendar_path": _lexical_path(DEFAULT_CALENDAR),
        "plan_path": manifest_lexical.with_name(f"{manifest_lexical.stem}.plan.json"),
        "canary_receipt_path": manifest_lexical.with_name(f"{manifest_lexical.stem}.canary.receipt.json"),
        "canary_audit_path": manifest_lexical.with_name(f"{manifest_lexical.stem}.canary.audit.json"),
        "audit_path": journal_lexical.with_name("a_share_kline_repair.apply.audit.json"),
    }
    for name, value in canonical_values.items():
        _validate_no_reparse_components(value, label=f"recovery canonical {name}")

    declared_roots = plan.get("roots")
    if not isinstance(declared_roots, Mapping):
        raise RepairError("strict recovery plan lacks canonical roots")
    if set(declared_roots) != set(expected):
        raise RepairError("strict recovery plan roots are incomplete")
    roots: dict[str, Path] = {}
    for name, expected_path in expected.items():
        declared = plan.get(name)
        nested = declared_roots.get(name)
        if declared in (None, "") or nested in (None, ""):
            raise RepairError(f"strict recovery plan root is missing: {name}")
        _validate_no_reparse_components(declared, label=f"recovery plan {name}")
        _validate_no_reparse_components(nested, label=f"recovery roots.{name}")
        declared_path = _lexical_path(declared)
        nested_path = _lexical_path(nested)
        if declared_path != expected_path or nested_path != expected_path:
            raise RepairError(f"strict recovery root is not canonical: {name}")
        roots[name] = expected_path

    state_root = _lexical_path(plan.get("state_root") or "")
    if state_root != _lexical_path(CLI_CANONICAL_STATE_ROOT):
        raise RepairError("strict recovery state_root is not canonical")
    all_roots = {
        "cache_root": roots["cache_root"],
        "staging_root": roots["staging_root"],
        "quarantine_root": roots["quarantine_root"],
        "state_root": state_root,
    }
    root_names = list(all_roots)
    for index, left_name in enumerate(root_names):
        left = all_roots[left_name]
        for right_name in root_names[index + 1 :]:
            right = all_roots[right_name]
            if left == right or left in right.parents or right in left.parents:
                raise RepairError(f"strict recovery roots overlap: {left_name}/{right_name}")
    for name, expected_path in (
        ("plan_path", canonical_values["plan_path"]),
        ("canary_receipt_path", canonical_values["canary_receipt_path"]),
        ("canary_audit_path", canonical_values["canary_audit_path"]),
        ("audit_path", canonical_values["audit_path"]),
    ):
        value = plan.get(name)
        if value in (None, ""):
            raise RepairError(f"strict recovery plan path is missing: {name}")
        _validate_no_reparse_components(value, label=f"recovery plan {name}")
        if _lexical_path(value) != expected_path:
            raise RepairError(f"strict recovery plan path is not canonical: {name}")
    calendar_value = plan.get("calendar_path")
    if calendar_value not in (None, ""):
        _validate_no_reparse_components(calendar_value, label="recovery plan calendar_path")
        if _lexical_path(calendar_value) != canonical_values["calendar_path"]:
            raise RepairError("strict recovery plan calendar path is not canonical")

    source_run = plan.get("source_run")
    if source_run not in (None, ""):
        _validate_no_reparse_components(source_run, label="recovery source_run")
        source_root = _lexical_path(source_run)
        for name, root in expected.items():
            if source_root == root or source_root in root.parents or root in source_root.parents:
                raise RepairError(f"strict recovery source_run overlaps production root: {name}")

    targets = plan.get("targets")
    if not isinstance(targets, list) or (require_targets and not targets):
        raise RepairError("strict recovery plan targets are missing")
    level = str(plan.get("base_level") or "5M").upper()
    symbols: list[str] = []
    for target in targets:
        if not isinstance(target, Mapping) or not str(target.get("symbol") or ""):
            raise RepairError("strict recovery target is malformed")
        symbols.append(str(target.get("symbol") or ""))
        target_path = target.get("cache_path")
        if target_path in (None, ""):
            raise RepairError(f"strict recovery target cache is missing: {target.get('symbol')}")
        _validate_no_reparse_components(target_path, label=f"recovery target cache:{target.get('symbol')}")
        expected_target = _lexical_path(cache_path_for_symbol(expected["cache_root"], str(target["symbol"]), level))
        if _lexical_path(target_path) != expected_target:
            raise RepairError(f"strict recovery target cache is not canonical: {target.get('symbol')}")
    if len(symbols) != len(set(symbols)):
        raise RepairError("strict recovery plan targets are not unique")
    return roots


def _validate_strict_canonical_roots(plan: Mapping[str, Any]) -> dict[str, Path]:
    """Validate the repository-owned production transaction domain.

    This guard is shared by canary/apply/rollback/journal recovery rather than
    being a CLI-only check.  A strict API call must never be able to redirect
    a transaction to a temporary or operator-selected root.
    """

    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("strict production policy revision is unsupported")
    if str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("strict production candidate merge revision is unsupported")
    canonical_base_paths = {
        "cache_root": CLI_CANONICAL_CACHE_ROOT,
        "staging_root": CLI_CANONICAL_STAGING_ROOT,
        "quarantine_root": CLI_CANONICAL_QUARANTINE_ROOT,
        "state_root": CLI_CANONICAL_STATE_ROOT,
        "manifest": CLI_CANONICAL_MANIFEST,
        "journal": CLI_CANONICAL_JOURNAL,
        "lock": CLI_CANONICAL_LOCK,
        "calendar": DEFAULT_CALENDAR,
    }
    for name, value in canonical_base_paths.items():
        _validate_no_reparse_components(value, label=f"canonical {name}")
    manifest_lexical = _lexical_path(CLI_CANONICAL_MANIFEST)
    journal_lexical = _lexical_path(CLI_CANONICAL_JOURNAL)
    canonical_artifact_paths = {
        "plan": manifest_lexical.with_name(f"{manifest_lexical.stem}.plan.json"),
        "canary_receipt": manifest_lexical.with_name(f"{manifest_lexical.stem}.canary.receipt.json"),
        "canary_audit": manifest_lexical.with_name(f"{manifest_lexical.stem}.canary.audit.json"),
        "apply_audit": journal_lexical.with_name("a_share_kline_repair.apply.audit.json"),
    }
    for name, value in canonical_artifact_paths.items():
        _validate_no_reparse_components(value, label=f"canonical {name}")
    expected = {
        "cache_root": _lexical_path(CLI_CANONICAL_CACHE_ROOT),
        "staging_root": _lexical_path(CLI_CANONICAL_STAGING_ROOT),
        "quarantine_root": _lexical_path(CLI_CANONICAL_QUARANTINE_ROOT),
        "manifest_path": _lexical_path(CLI_CANONICAL_MANIFEST),
        "journal_path": _lexical_path(CLI_CANONICAL_JOURNAL),
        "lock_path": _lexical_path(CLI_CANONICAL_LOCK),
    }
    for name in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path", "state_root", "plan_path", "canary_receipt_path", "canary_audit_path", "audit_path", "calendar_path", "source_run"):
        value = plan.get(name)
        if value not in (None, ""):
            _validate_no_reparse_components(value, label=f"strict {name}")
    declared_roots = plan.get("roots")
    if isinstance(declared_roots, Mapping):
        for name in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path"):
            value = declared_roots.get(name)
            if value not in (None, ""):
                _validate_no_reparse_components(value, label=f"strict roots.{name}")
    for target in plan.get("targets") or []:
        if isinstance(target, Mapping) and target.get("cache_path") not in (None, ""):
            _validate_no_reparse_components(target["cache_path"], label=f"strict target cache:{target.get('symbol')}")
    declared_roots = plan.get("roots") if isinstance(plan.get("roots"), Mapping) else plan
    roots: dict[str, Path] = {}
    for name, path in expected.items():
        declared = declared_roots.get(name) if isinstance(declared_roots, Mapping) else None
        if declared in (None, ""):
            declared = plan.get(name)
        if declared in (None, ""):
            raise RepairError(f"strict production plan root is missing: {name}")
        roots[name] = _lexical_path(declared)
        if roots[name] != path:
            raise RepairError(f"strict production root is not canonical: {name}")
    state_root = _lexical_path(str(plan.get("state_root") or ""))
    root_domain = {
        "cache_root": roots["cache_root"],
        "staging_root": roots["staging_root"],
        "quarantine_root": roots["quarantine_root"],
        "state_root": state_root,
    }
    root_names = list(root_domain)
    for index, left_name in enumerate(root_names):
        left = root_domain[left_name]
        for right_name in root_names[index + 1 :]:
            right = root_domain[right_name]
            if left == right or left in right.parents or right in left.parents:
                raise RepairError(f"strict production roots overlap: {left_name}/{right_name}")
    for name, path in expected.items():
        declared = plan.get(name)
        if declared in (None, "") or _lexical_path(str(declared)) != path:
            raise RepairError(f"strict production top-level root is not canonical: {name}")
    if state_root != _lexical_path(CLI_CANONICAL_STATE_ROOT):
        raise RepairError("strict production state_root is not canonical")
    expected_plan = _lexical_path(_canonical_plan_path())
    expected_receipt = _lexical_path(_canonical_canary_receipt_path())
    expected_audit = _lexical_path(_canonical_canary_audit_path())
    expected_apply_audit = _lexical_path(_canonical_apply_audit_path())
    plan_path = _lexical_path(str(plan.get("plan_path") or ""))
    receipt_path = _lexical_path(str(plan.get("canary_receipt_path") or ""))
    if plan_path != expected_plan:
        raise RepairError("strict production plan_path is not canonical")
    if receipt_path != expected_receipt:
        raise RepairError("strict production canary_receipt_path is not canonical")
    audit_path = _lexical_path(str(plan.get("canary_audit_path") or ""))
    if audit_path != expected_audit:
        raise RepairError("strict production canary_audit_path is not canonical")
    apply_audit_path = _lexical_path(str(plan.get("audit_path") or ""))
    if apply_audit_path != expected_apply_audit:
        raise RepairError("strict production audit_path is not canonical")
    if expected_plan.parent != CLI_CANONICAL_MANIFEST.parent or expected_receipt.parent != CLI_CANONICAL_MANIFEST.parent or expected_audit.parent != CLI_CANONICAL_MANIFEST.parent:
        raise RepairError("strict production plan artifacts must reside under var/ops")
    source_root = _lexical_path(str(plan.get("source_run") or ""))
    for name, path in expected.items():
        lexical_root = _lexical_path(path)
        if source_root == lexical_root or source_root in lexical_root.parents or lexical_root in source_root.parents:
            raise RepairError(f"strict source_run overlaps production root: {name}")
    calendar_path = _lexical_path(str(plan.get("calendar_path") or ""))
    if calendar_path != _lexical_path(DEFAULT_CALENDAR):
        raise RepairError("strict production calendar path is not repository canonical")
    current_calendar_sha = _sha256_file(DEFAULT_CALENDAR) if DEFAULT_CALENDAR.is_file() else ""
    if not current_calendar_sha or str(plan.get("calendar_sha256") or "").lower() != current_calendar_sha:
        raise RepairError("strict production calendar SHA is stale or missing")
    return roots


def _validate_strict_apply_plan(
    plan: Mapping[str, Any],
    *,
    check_live_targets: bool = True,
) -> dict[str, Path]:
    """Enforce the immutable v4 production plan contract at apply time."""
    if str(plan.get("schema_version") or "") != REPAIR_PLAN_SCHEMA_VERSION:
        raise RepairError("apply requires repair plan schema v4")
    if plan.get("strict_source") is not True:
        raise RepairError("apply requires strict_source=true")
    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("apply requires the current overlap-preservation policy")
    if str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("apply requires the current candidate merge revision")
    # Every strict v4 production transaction is the audited offline
    # sentinel-only workflow.  Fail closed before source re-authorization (or
    # any provider fetch) so a digest-recomputed online v4 plan cannot fall
    # back to legacy network repair semantics.
    if not _offline_plan_enabled(plan):
        raise RepairError("strict v4 apply requires offline_repair=true")
    apply_targets, deferred_targets = _offline_target_lists(plan)
    if len(apply_targets) != DEFAULT_LEGACY_SENTINEL_COUNT or len(deferred_targets) != DEFAULT_CLEAN_PRIOR_TOPUP_COUNT:
        raise RepairError("apply requires the 373/8 offline target split")
    if int(plan.get("apply_target_count") or 0) != len(apply_targets) or int(plan.get("deferred_clean_target_count") or 0) != len(deferred_targets):
        raise RepairError("apply offline target counts do not match the immutable plan")
    authorization = plan.get("source_authorization")
    if not isinstance(authorization, Mapping):
        raise RepairError("apply requires complete source authorization")
    required = (
        "manifest_path", "manifest_sha256", "child_error_path", "child_error_sha256",
        "blocked_diagnostics_path", "blocked_diagnostics_sha256", "scan_results_path",
        "scan_results_sha256", "inventory_digest", "run_id", "trade_date",
    )
    if any(not str(authorization.get(key) or "").strip() for key in required):
        raise RepairError("apply source authorization is incomplete")
    # This must happen before any canary fetch, apply fetch, journal recovery,
    # or cache swap.  Do not let a caller opt out by supplying a plan whose
    # digest was recomputed after mutating the source run.
    fresh_authorization = _reauthorize_source_for_plan(plan)
    for key in (
        "manifest_sha256", "child_error_sha256", "blocked_diagnostics_sha256",
        "scan_results_sha256", "inventory_digest",
    ):
        value = str(authorization.get(key) or "").strip().lower()
        if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
            raise RepairError(f"apply source authorization SHA is invalid: {key}")
    roots = _validate_strict_canonical_roots(plan)
    state_root = _resolve_path(str(plan.get("state_root") or ""))
    if roots["lock_path"] != state_root / "a_share_daily_scan.lock":
        raise RepairError("apply lock must be the production state lock")
    if roots["journal_path"] != state_root / "a_share_kline_repair.journal.json":
        raise RepairError("apply journal must reside at the production state root")
    if int(plan.get("min_rows") or 0) != PRODUCTION_MIN_ROWS:
        raise RepairError("strict production min_rows must equal the fixed production value")
    if str(plan.get("base_level") or "").upper() != "5M":
        raise RepairError("strict production base_level must be 5M")
    auth_trade_date = str(fresh_authorization.get("trade_date") or "").strip()
    try:
        auth_day = date.fromisoformat(auth_trade_date)
    except ValueError as exc:
        raise RepairError("fresh source authorization trade_date is invalid") from exc
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    if str(window.get("trade_date") or "") != auth_trade_date:
        raise RepairError("strict plan window trade_date differs from fresh source authorization")
    expected_cutoff = datetime.combine(auth_day, time(15, 0))
    expected_end = expected_cutoff + timedelta(minutes=5)
    try:
        planned_cutoff = datetime.fromisoformat(str(window.get("cutoff_dt") or ""))
        planned_end = datetime.fromisoformat(str(window.get("end_dt_exclusive") or ""))
    except ValueError as exc:
        raise RepairError("strict plan window timestamps are invalid") from exc
    if planned_cutoff != expected_cutoff or planned_end != expected_end:
        raise RepairError("strict plan window is not exactly source trade_date 15:00-15:05")
    if str(plan.get("calendar_path") or "") != str(DEFAULT_CALENDAR.resolve()):
        raise RepairError("strict plan calendar path is not canonical")
    target_symbols = {str(item.get("symbol") or "") for item in plan.get("targets") or []}
    authorized_symbols = set(dict(authorization.get("source_sha_by_symbol") or {}))
    if not target_symbols or target_symbols != authorized_symbols:
        raise RepairError("apply target set does not exactly match source authorization")
    if _canonical_json(dict(authorization.get("source_sha_by_symbol") or {})) != _canonical_json(dict(fresh_authorization.get("source_sha_by_symbol") or {})):
        raise RepairError("apply source target SHA map differs from freshly authorized source")
    if check_live_targets:
        _validate_live_strict_targets(plan, fresh_authorization, roots=roots, cutoff_dt=expected_cutoff)
    return roots


def _enforce_production_cli_roots(plan: Mapping[str, Any]) -> None:
    """Require the fixed repository roots for the production CLI boundary."""
    _validate_strict_canonical_roots(plan)


def _canary_receipt_path(plan: Mapping[str, Any]) -> Path:
    path_fn = _lexical_path if bool(plan.get("strict_source")) else _resolve_path
    explicit = str(plan.get("canary_receipt_path") or "").strip()
    if explicit:
        return path_fn(explicit)
    plan_path = str(plan.get("plan_path") or "").strip()
    if plan_path:
        path = path_fn(plan_path)
        return path.with_name(path.stem + ".canary.receipt.json")
    raise RepairError("strict plan lacks canary receipt path")


def _canary_audit_path(plan: Mapping[str, Any]) -> Path:
    path_fn = _lexical_path if bool(plan.get("strict_source")) else _resolve_path
    explicit = str(plan.get("canary_audit_path") or "").strip()
    if explicit:
        return path_fn(explicit)
    receipt = _canary_receipt_path(plan)
    return receipt.with_name(receipt.name.replace(".receipt.json", ".audit.json"))


def _canary_sample_targets(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    sentinel = sorted(
        (item for item in targets if str(item.get("classification") or "") == "legacy_sentinel"),
        key=lambda item: str(item.get("symbol") or ""),
    )
    topup = sorted(
        (item for item in targets if str(item.get("classification") or "") == "clean_prior_topup"),
        key=lambda item: str(item.get("symbol") or ""),
    )
    if len(sentinel) < 3 or len(topup) < 8:
        raise RepairError("canary requires at least 3 sentinel and 8 clean-prior-topup targets")
    return sentinel[:3] + topup[:8]


def _bind_real_tdx_evidence(
    evidence: list[dict[str, Any]],
    *,
    symbol: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    cutoff_dt: datetime,
    normalized_digest: str,
) -> list[dict[str, Any]]:
    """Bind provider evidence to the exact request and normalized rows seen.

    The data-source layer hashes provider raw/normalized payloads.  The repair
    layer additionally records the digest of the rows that crossed its own
    validation boundary, so a receipt cannot claim a normalized event for a
    different candidate stream.
    """

    if not _is_sha256_text(normalized_digest):
        raise RepairError(f"strict TDX repair normalized digest is invalid: {symbol}")
    expected_range = {
        "start_dt": start_dt.isoformat(),
        "end_dt_exclusive": end_dt_exclusive.isoformat(),
    }
    bound: list[dict[str, Any]] = []
    for item in evidence:
        if str(item.get("symbol") or "") != symbol:
            continue
        item["requested_cutoff_dt"] = cutoff_dt.isoformat()
        item["requested_range"] = dict(expected_range)
        if str(item.get("page") or "") == "normalized":
            item["repair_normalized_sha256"] = normalized_digest
        bound.append(dict(item))
    return bound


def _validate_real_tdx_evidence(
    events: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    cutoff_dt: datetime,
    normalized_digest: str | None = None,
) -> list[dict[str, Any]]:
    """Validate the successful TDX attempt without discarding retry audit.

    TDX can emit an ``error`` event for an early endpoint attempt and then
    succeed against a later endpoint.  Those earlier events remain in the
    receipt for audit, but only the one attempt containing the unique
    ``normalized`` event is part of the final binding.  That selected attempt
    must contain at least one integer page and all selected events must agree
    on endpoint and requested range.
    """

    expected_range = {
        "start_dt": start_dt.isoformat(),
        "end_dt_exclusive": end_dt_exclusive.isoformat(),
    }
    expected_cutoff = cutoff_dt.isoformat()
    previous_attempt = 0
    for raw in events:
        if not isinstance(raw, Mapping):
            raise RepairError(f"strict TDX evidence event is malformed: {symbol}")
        attempt = raw.get("attempt")
        if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt <= 0:
            raise RepairError(f"strict TDX evidence attempt is invalid: {symbol}")
        if attempt < previous_attempt:
            raise RepairError(f"strict TDX evidence attempts are not monotonic: {symbol}")
        previous_attempt = attempt
    normalized_events: list[Mapping[str, Any]] = []
    for raw in events:
        if isinstance(raw, Mapping) and raw.get("page") == "normalized":
            normalized_events.append(raw)
    if len(normalized_events) != 1:
        raise RepairError(f"strict TDX evidence requires exactly one normalized event: {symbol}")
    normalized_event = normalized_events[0]
    selected_attempt = normalized_event.get("attempt")
    if not isinstance(selected_attempt, int) or isinstance(selected_attempt, bool) or selected_attempt <= 0:
        raise RepairError(f"strict TDX normalized attempt is invalid: {symbol}")

    selected: list[Mapping[str, Any]] = []
    integer_pages: list[Mapping[str, Any]] = []
    integer_page_numbers: list[int] = []
    for raw in events:
        # Failed attempts are deliberately audit-only.  Do not reject their
        # diagnostic endpoint or malformed page while selecting the success.
        attempt = raw.get("attempt")
        if attempt != selected_attempt:
            continue
        if raw.get("page") == "error":
            raise RepairError(f"strict TDX successful attempt contains an error event: {symbol}")
        page = raw.get("page")
        if page != "normalized" and (not isinstance(page, int) or isinstance(page, bool) or page < 0):
            raise RepairError(f"strict TDX evidence page is invalid: {symbol}")
        selected.append(raw)
        if page != "normalized":
            integer_pages.append(raw)
            integer_page_numbers.append(int(page))
    if (
        len(integer_pages) < 1
        or len(selected) != len(integer_pages) + 1
        or selected[-1].get("page") != "normalized"
        or integer_page_numbers != list(range(len(integer_pages)))
    ):
        raise RepairError(f"strict TDX successful attempt lacks exactly one normalized page and an integer page: {symbol}")

    bound_endpoint: str | None = None
    bound_range: str | None = None
    validated: list[dict[str, Any]] = []
    for raw in selected:
        endpoint = str(raw.get("endpoint") or "").strip()
        if endpoint.lower().startswith("diagnostic:") or endpoint.lower() in {"", "unknown"}:
            raise RepairError(f"strict TDX evidence endpoint is missing or diagnostic: {symbol}")
        if bound_endpoint is None:
            bound_endpoint = endpoint
        elif endpoint != bound_endpoint:
            raise RepairError(f"strict TDX evidence endpoint drift: {symbol}")
        if str(raw.get("symbol") or "") != symbol:
            raise RepairError(f"strict TDX evidence symbol mismatch: {symbol}")
        if _canonical_json(raw.get("range") or {}) != _canonical_json(expected_range):
            raise RepairError(f"strict TDX evidence requested range mismatch: {symbol}")
        requested_range = raw.get("requested_range")
        if requested_range not in (None, {}) and (
            not isinstance(requested_range, Mapping)
            or _canonical_json(requested_range) != _canonical_json(expected_range)
        ):
            raise RepairError(f"strict TDX evidence bound range mismatch: {symbol}")
        range_key = _canonical_json(raw.get("range") or expected_range)
        if bound_range is None:
            bound_range = range_key
        elif range_key != bound_range:
            raise RepairError(f"strict TDX evidence bound range drift: {symbol}")
        requested_cutoff = raw.get("requested_cutoff_dt")
        if requested_cutoff not in (None, "") and str(requested_cutoff) != expected_cutoff:
            raise RepairError(f"strict TDX evidence requested cutoff mismatch: {symbol}")
        count = raw.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise RepairError(f"strict TDX evidence count is invalid: {symbol}")
        page = raw.get("page")
        if page != "normalized":
            if not _is_sha256_text(raw.get("raw_sha256")):
                raise RepairError(f"strict TDX evidence raw_sha256 is invalid: {symbol}")
            validated.append(dict(raw))
            continue
        if not _is_sha256_text(raw.get("normalized_sha256")):
            raise RepairError(f"strict TDX evidence normalized_sha256 is invalid: {symbol}")
        repair_digest = raw.get("repair_normalized_sha256")
        if not _is_sha256_text(repair_digest):
            raise RepairError(f"strict TDX evidence repair_normalized_sha256 is invalid: {symbol}")
        if normalized_digest is not None and str(repair_digest).lower() != str(normalized_digest).lower():
            raise RepairError(f"strict TDX evidence normalized content binding mismatch: {symbol}")
        if int(count) <= 0:
            raise RepairError(f"strict TDX evidence normalized event is empty: {symbol}")
        observed_at = str(raw.get("observed_at") or "").strip()
        if not observed_at:
            raise RepairError(f"strict TDX normalized observed_at is missing: {symbol}")
        try:
            datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RepairError(f"strict TDX normalized observed_at is invalid: {symbol}") from exc
        validated.append(dict(raw))
    return validated


def _fixed11_candidate_map(
    records: Sequence[Mapping[str, Any]],
    *,
    symbols: Iterable[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return the stable symbol-to-candidate binding for the canary's 11 rows."""

    wanted = {str(symbol) for symbol in symbols} if symbols is not None else None
    result: dict[str, dict[str, Any]] = {}
    for record in records:
        symbol = str(record.get("symbol") or "").strip()
        status = str(record.get("status") or "").strip().lower()
        # Canary records carry an explicit validation status.  Apply target
        # projections are already immutable plan records and intentionally do
        # not carry that operational status; both forms must project to the
        # same fixed-11 identity.
        if not symbol or (wanted is not None and symbol not in wanted) or status not in {"", "validated"}:
            continue
        first_dt = record.get("first_dt")
        if first_dt in (None, ""):
            first_dt = record.get("staged_first_dt")
        last_dt = record.get("last_dt")
        if last_dt in (None, ""):
            last_dt = record.get("staged_last_dt")
        row_count = record.get("row_count")
        if row_count in (None, ""):
            row_count = record.get("staged_row_count")
        result[symbol] = {
            "candidate_sha256": str(record.get("candidate_sha256") or ""),
            "staged_sha256": str(record.get("staged_sha256") or ""),
            "first_dt": str(first_dt or ""),
            "last_dt": str(last_dt or ""),
            "row_count": int(row_count or 0),
        }
    return {symbol: result[symbol] for symbol in sorted(result)}


def _validate_offline_canary_receipt(
    plan: Mapping[str, Any],
    *,
    receipt_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate v4 offline canary evidence without provider/network access."""

    strict = bool(plan.get("strict_source"))
    transaction_path = _lexical_path if strict else _resolve_path
    path = _canary_receipt_path(plan) if receipt_path is None else transaction_path(receipt_path)
    if not path.is_file():
        raise RepairError("successful offline canary receipt is required before apply")
    receipt = _load_json(path)
    if not isinstance(receipt, Mapping):
        raise RepairError("offline canary receipt must be an object")
    if receipt.get("schema_version") != CANARY_RECEIPT_SCHEMA_VERSION or receipt.get("status") != "CANARY_SUCCEEDED":
        raise RepairError("offline canary receipt schema/status is unsupported")
    if str(receipt.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("offline canary receipt plan digest mismatch")
    if not bool(receipt.get("offline_repair")) or receipt.get("network_called") is not False:
        raise RepairError("offline canary receipt is not explicitly network-free")
    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION or str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("offline canary plan policy revision is unsupported")
    if str(receipt.get("repair_policy") or "") != REPAIR_POLICY or str(receipt.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION or str(receipt.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("offline canary receipt policy revision mismatch")
    apply_targets, deferred_targets = _offline_target_lists(plan)
    expected_count = len(apply_targets) + len(deferred_targets)
    for field, value in (
        ("apply_target_count", len(apply_targets)),
        ("deferred_clean_target_count", len(deferred_targets)),
        ("mutation_target_count", len(apply_targets)),
        ("no_mutation_target_count", len(deferred_targets)),
    ):
        if int(receipt.get(field) or -1) != value:
            raise RepairError(f"offline canary receipt {field} mismatch")
    if int(receipt.get("historical_values_adopted") or 0) != 0:
        raise RepairError("offline canary receipt adopted historical values")
    expected_auth = plan.get("source_authorization") if isinstance(plan.get("source_authorization"), Mapping) else {}
    expected_auth_digest = str(plan.get("source_authorization_digest") or _source_authorization_digest(expected_auth)).lower()
    if str(receipt.get("source_authorization_digest") or "").lower() != expected_auth_digest:
        raise RepairError("offline canary receipt source authorization digest mismatch")
    roots = _validate_recovery_canonical_roots(plan) if strict else _plan_roots(plan)
    expected_staging_root = roots["staging_root"] / "canary" / str(plan.get("plan_digest") or "")[:16]
    if transaction_path(str(receipt.get("staging_root") or "")) != expected_staging_root:
        raise RepairError("offline canary receipt staging root differs from plan")
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    expected_window = {
        "start_dt": str(window.get("start_dt") or ""),
        "cutoff_dt": str(window.get("cutoff_dt") or ""),
        "end_dt_exclusive": str(window.get("end_dt_exclusive") or ""),
    }
    if _canonical_json(receipt.get("window") or {}) != _canonical_json(expected_window):
        raise RepairError("offline canary receipt time window differs from plan")
    calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
    expected_calendar = {"path": str(calendar_path), "sha256": str(plan.get("calendar_sha256") or "").lower()}
    if _canonical_json(receipt.get("calendar") or {}) != _canonical_json(expected_calendar) or not _file_has_sha(calendar_path, expected_calendar["sha256"]):
        raise RepairError("offline canary receipt calendar binding drift")
    try:
        start_dt = datetime.fromisoformat(expected_window["start_dt"])
        cutoff_dt = datetime.fromisoformat(expected_window["cutoff_dt"])
        calendar = TradingCalendar(str(calendar_path))
    except (CalendarDataError, TypeError, ValueError) as exc:
        raise RepairError("offline canary receipt calendar/window is invalid") from exc
    audit_path = transaction_path(str(receipt.get("canary_audit_path") or ""))
    if audit_path != _canary_audit_path(plan) or not audit_path.is_file():
        raise RepairError("offline canary audit path is missing or non-canonical")
    audit = _load_json(audit_path)
    if not isinstance(audit, Mapping) or audit.get("schema_version") != CANARY_RECEIPT_SCHEMA_VERSION or audit.get("status") != "CANARY_AUDIT":
        raise RepairError("offline canary audit is missing or unsupported")
    if str(audit.get("plan_digest") or "") != str(plan.get("plan_digest") or "") or audit.get("network_called") is not False:
        raise RepairError("offline canary audit binding/network mismatch")
    audit_body = {key: value for key, value in audit.items() if key != "audit_sha256"}
    audit_sha = _sha256_bytes(_canonical_json(audit_body).encode("utf-8"))
    if str(audit.get("audit_sha256") or "") != audit_sha or str(receipt.get("audit_sha256") or "") != audit_sha:
        raise RepairError("offline canary audit content SHA mismatch")
    if _canonical_json(audit.get("targets") or []) != _canonical_json(receipt.get("targets") or []):
        raise RepairError("offline canary audit target content mismatch")
    records = [dict(item) for item in receipt.get("targets") or [] if isinstance(item, Mapping)]
    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    if len(records) != expected_count or [str(item.get("symbol") or "") for item in records] != [str(item.get("symbol") or "") for item in targets]:
        raise RepairError("offline canary receipt target order/count mismatch")
    by_plan = {str(item.get("symbol") or ""): item for item in targets}
    by_record: dict[str, Mapping[str, Any]] = {}
    for record in records:
        symbol = str(record.get("symbol") or "")
        target = by_plan.get(symbol)
        if target is None or symbol in by_record:
            raise RepairError(f"offline canary receipt target set mismatch: {symbol}")
        by_record[symbol] = record
        original = transaction_path(str(record.get("original_path") or ""))
        if original != transaction_path(str(target.get("cache_path") or "")) or record.get("original_exists") is not True:
            raise RepairError(f"offline canary original path mismatch: {symbol}")
        original_sha = str(target.get("original_sha256") or "").lower()
        if str(record.get("original_sha256") or "").lower() != original_sha or not _file_has_sha(original, original_sha):
            raise RepairError(f"offline canary original SHA drift: {symbol}")
        if str(record.get("source_inventory_sha256") or "") != str(target.get("source_inventory_sha256") or ""):
            raise RepairError(f"offline canary source inventory SHA mismatch: {symbol}")
        candidate, view, summary = _offline_prepare_target(
            target,
            _raw_cache_rows(original),
            base_level=str(plan.get("base_level") or "5M"),
            start_dt=start_dt,
            cutoff_dt=cutoff_dt,
            min_rows=int(plan.get("min_rows") or 0),
            calendar=calendar,
        )
        no_mutation = candidate is None
        if bool(record.get("no_mutation_required")) != no_mutation or str(record.get("mutation_status") or "") != str(summary.get("mutation_status") or ""):
            raise RepairError(f"offline canary target mutation status mismatch: {symbol}")
        if no_mutation:
            if record.get("staged_path") not in (None, "") or record.get("staged_exists") is not False:
                raise RepairError(f"offline canary clean target has staging: {symbol}")
            if str(record.get("candidate_sha256") or "") != original_sha or str(record.get("replacement_sha256") or "") != original_sha:
                raise RepairError(f"offline canary clean target SHA binding mismatch: {symbol}")
            if str(record.get("active_pre_sha256") or "") != original_sha or str(record.get("active_post_sha256") or "") != original_sha:
                raise RepairError(f"offline canary clean target active SHA changed: {symbol}")
        else:
            staged = transaction_path(str(record.get("staged_path") or ""))
            if expected_staging_root not in staged.parents or record.get("staged_exists") is not True:
                raise RepairError(f"offline canary staged path escapes root: {symbol}")
            staged_sha = str(record.get("staged_sha256") or "").lower()
            if not _file_has_sha(staged, staged_sha) or staged_sha != str(record.get("candidate_sha256") or "").lower() or staged_sha != str(record.get("replacement_sha256") or "").lower():
                raise RepairError(f"offline canary staged SHA binding mismatch: {symbol}")
            loaded = load_cached_klines(staged.parent.parent, symbol, str(plan.get("base_level") or "5M"), bar_time_semantics="end", market="cn_sh_sz")
            validated = _validate_offline_candidate_rows(
                loaded,
                base_level=str(plan.get("base_level") or "5M"),
                start_dt=start_dt,
                cutoff_dt=cutoff_dt,
                min_rows=int(plan.get("min_rows") or 0),
                calendar=calendar,
                symbol=symbol,
            )
            if int(record.get("row_count") or 0) != len(validated):
                raise RepairError(f"offline canary staged candidate content mismatch: {symbol}")
            if str(record.get("active_post_sha256") or ""):
                raise RepairError(f"offline canary active post SHA is non-empty: {symbol}")
        if int(record.get("historical_values_adopted") or 0) != 0 or record.get("network_called") is not False:
            raise RepairError(f"offline canary target adopted data or called network: {symbol}")
    candidate_merge_digest = _offline_candidate_merge_digest(records)
    if str(receipt.get("candidate_merge_digest") or "") != candidate_merge_digest or str(audit.get("candidate_merge_digest") or "") != candidate_merge_digest:
        raise RepairError("offline canary candidate merge digest mismatch")
    if _canonical_json(receipt.get("offline_target_map") or {}) != _canonical_json(_offline_target_map(records)):
        raise RepairError("offline canary target map mismatch")
    return dict(receipt)


def _validate_canary_receipt(plan: Mapping[str, Any], *, receipt_path: str | Path | None = None) -> dict[str, Any]:
    if _offline_plan_enabled(plan):
        return _validate_offline_canary_receipt(plan, receipt_path=receipt_path)
    strict = bool(plan.get("strict_source"))
    transaction_path = _lexical_path if strict else _resolve_path
    if receipt_path is not None and strict and transaction_path(receipt_path) != _lexical_path(_canonical_canary_receipt_path()):
        raise RepairError("strict canary receipt_path override is forbidden")
    path = _canary_receipt_path(plan) if receipt_path is None else transaction_path(receipt_path)
    if not path.is_file():
        raise RepairError("successful canary receipt is required before apply")
    receipt = _load_json(path)
    if not isinstance(receipt, Mapping):
        raise RepairError("canary receipt must be an object")
    if receipt.get("schema_version") != CANARY_RECEIPT_SCHEMA_VERSION:
        raise RepairError("canary receipt schema must be v4")
    if receipt.get("status") != "CANARY_SUCCEEDED" or str(receipt.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("canary receipt does not bind the immutable plan digest")
    if str(plan.get("repair_policy") or "") != REPAIR_POLICY or str(plan.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("canary plan policy revision is unsupported")
    if str(plan.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("canary plan candidate merge revision is unsupported")
    if str(receipt.get("repair_policy") or "") != REPAIR_POLICY or str(receipt.get("repair_policy_revision") or "") != REPAIR_POLICY_REVISION:
        raise RepairError("canary receipt policy revision mismatch")
    if str(receipt.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("canary receipt candidate merge revision mismatch")
    expected_auth = plan.get("source_authorization") if isinstance(plan.get("source_authorization"), Mapping) else {}
    expected_auth_digest = str(plan.get("source_authorization_digest") or _source_authorization_digest(expected_auth)).lower()
    if str(receipt.get("source_authorization_digest") or "").lower() != expected_auth_digest:
        raise RepairError("canary receipt source authorization digest mismatch")
    if str(receipt.get("source_run") or "") != str(plan.get("source_run") or ""):
        raise RepairError("canary receipt source run mismatch")
    roots = _validate_recovery_canonical_roots(plan) if strict else _plan_roots(plan)
    expected_staging_root = roots["staging_root"] / "canary" / str(plan.get("plan_digest") or "")[:16]
    receipt_staging_root = transaction_path(str(receipt.get("staging_root") or ""))
    if receipt_staging_root != expected_staging_root:
        raise RepairError("canary receipt staging root differs from immutable plan")
    if str(receipt.get("run_id") or "") != str(expected_auth.get("run_id") or "") or str(receipt.get("trade_date") or "") != str(expected_auth.get("trade_date") or ""):
        raise RepairError("canary receipt source identity mismatch")
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    if _canonical_json(receipt.get("window") or {}) != _canonical_json({
        "start_dt": str(window.get("start_dt") or ""),
        "cutoff_dt": str(window.get("cutoff_dt") or ""),
        "end_dt_exclusive": str(window.get("end_dt_exclusive") or ""),
    }):
        raise RepairError("canary receipt time window differs from immutable plan")
    calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
    expected_calendar = {
        "path": str(calendar_path),
        "sha256": str(plan.get("calendar_sha256") or "").lower(),
    }
    if _canonical_json(receipt.get("calendar") or {}) != _canonical_json(expected_calendar):
        raise RepairError("canary receipt calendar binding differs from immutable plan")
    if not _file_has_sha(calendar_path, expected_calendar["sha256"]):
        raise RepairError("canary receipt calendar file drift")
    try:
        calendar = TradingCalendar(str(calendar_path))
        start_dt = datetime.fromisoformat(str(window.get("start_dt") or ""))
        cutoff_dt = datetime.fromisoformat(str(window.get("cutoff_dt") or ""))
    except (CalendarDataError, TypeError, ValueError) as exc:
        raise RepairError("canary receipt calendar/window is invalid") from exc
    audit_path = transaction_path(str(receipt.get("canary_audit_path") or ""))
    if audit_path != _canary_audit_path(plan) or not audit_path.is_file():
        raise RepairError("canary receipt audit path is not canonical or missing")
    audit = _load_json(audit_path)
    if not isinstance(audit, Mapping) or audit.get("status") != "CANARY_AUDIT":
        raise RepairError("canary audit is missing or not successful")
    if str(audit.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
        raise RepairError("canary audit plan digest mismatch")
    if str(audit.get("repair_policy") or "") != REPAIR_POLICY or str(audit.get("candidate_merge_revision") or "") != REPAIR_CANDIDATE_MERGE_REVISION:
        raise RepairError("canary audit policy mismatch")
    declared_audit_sha = str(audit.get("audit_sha256") or "")
    audit_body = {key: value for key, value in audit.items() if key != "audit_sha256"}
    if declared_audit_sha != _sha256_bytes(_canonical_json(audit_body).encode("utf-8")) or str(receipt.get("audit_sha256") or "") != declared_audit_sha:
        raise RepairError("canary audit content SHA mismatch")
    if _canonical_json(audit.get("targets") or []) != _canonical_json(receipt.get("targets") or []):
        raise RepairError("canary audit target content mismatch")
    receipt_fixed_map = receipt.get("fixed11_candidate_map")
    audit_fixed_map = audit.get("fixed11_candidate_map")
    if not isinstance(receipt_fixed_map, Mapping) or not isinstance(audit_fixed_map, Mapping):
        raise RepairError("canary fixed11 candidate map is missing")
    if _canonical_json(dict(audit_fixed_map)) != _canonical_json(dict(receipt_fixed_map)):
        raise RepairError("canary audit fixed11 candidate map mismatch")
    if receipt.get("restatement") is not None:
        raise RepairError("canary receipt restatement must be empty")
    if _canonical_json(receipt.get("removed_legacy_13_00") or {}) != _canonical_json(plan.get("removed_legacy_13_00") or {}):
        raise RepairError("canary receipt legacy 13:00 removal summary differs from plan")
    selected = receipt.get("targets")
    expected_targets = _canary_sample_targets(plan)
    expected_identity = [
        {
            "symbol": str(item.get("symbol") or ""),
            "classification": str(item.get("classification") or ""),
            "original_sha256": str(item.get("original_sha256") or ""),
            "source_inventory_sha256": str(item.get("source_inventory_sha256") or ""),
        }
        for item in expected_targets
    ]
    if _canonical_json(receipt.get("sample_identity") or []) != _canonical_json(expected_identity):
        raise RepairError("canary receipt sample identity is not the fixed 11-target set")
    if not isinstance(selected, list) or len(selected) != len(expected_targets) or not all(isinstance(item, Mapping) for item in selected):
        raise RepairError("canary receipt must contain exactly 11 selected targets")
    by_symbol = {str(item.get("symbol") or ""): item for item in expected_targets}
    if len(by_symbol) != len(expected_targets):
        raise RepairError("canary sample identity contains duplicate symbols")
    seen_symbols: set[str] = set()
    for record in selected:
        symbol = str(record.get("symbol") or "")
        if symbol in seen_symbols:
            raise RepairError(f"canary receipt contains duplicate sample: {symbol}")
        seen_symbols.add(symbol)
        target = by_symbol.get(symbol)
        if target is None:
            raise RepairError(f"canary receipt contains an unplanned sample: {symbol}")
        if record.get("status") != "validated" or str(record.get("classification") or "") != str(target.get("classification") or ""):
            raise RepairError(f"canary receipt target identity/status mismatch: {symbol}")
        if str(record.get("original_sha256") or "") != str(target.get("original_sha256") or ""):
            raise RepairError(f"canary receipt original SHA mismatch: {symbol}")
        if str(record.get("source_inventory_sha256") or "") != str(target.get("source_inventory_sha256") or ""):
            raise RepairError(f"canary receipt inventory SHA mismatch: {symbol}")
        if _canonical_json(record.get("removed_legacy_13_00") or []) != _canonical_json(target.get("removed_legacy_13_00") or []):
            raise RepairError(f"canary receipt legacy 13:00 removals mismatch: {symbol}")
        original = transaction_path(str(record.get("original_path") or ""))
        staged = transaction_path(str(record.get("staged_path") or ""))
        if original != transaction_path(str(target.get("cache_path") or "")) or record.get("original_exists") is not True:
            raise RepairError(f"canary receipt original path/existence mismatch: {symbol}")
        if not _file_has_sha(original, str(record.get("original_sha256") or "")):
            raise RepairError(f"canary receipt original file drift: {symbol}")
        if record.get("staged_exists") is not True or not _file_has_sha(staged, str(record.get("staged_sha256") or "")):
            raise RepairError(f"canary receipt staged file drift: {symbol}")
        if receipt_staging_root not in staged.parents:
            raise RepairError(f"canary receipt staged path escapes staging root: {symbol}")
        if str(record.get("replacement_sha256") or "") != str(record.get("staged_sha256") or ""):
            raise RepairError(f"canary receipt staged replacement SHA mismatch: {symbol}")
        if int(record.get("historical_values_adopted") or 0) != 0:
            raise RepairError(f"canary receipt adopted historical values: {symbol}")
        if str(record.get("active_pre_sha256") or "") != str(record.get("original_sha256") or "") or str(record.get("active_post_sha256") or ""):
            raise RepairError(f"canary receipt active cache SHA binding mismatch: {symbol}")
        if not isinstance(record.get("overlap_diff_summary"), Mapping):
            raise RepairError(f"canary receipt overlap audit is missing: {symbol}")
        if not isinstance(record.get("endpoint_evidence"), list) or not record.get("endpoint_evidence"):
            raise RepairError(f"canary receipt endpoint evidence is missing: {symbol}")
        expected_map_entry = receipt_fixed_map.get(symbol)
        if not isinstance(expected_map_entry, Mapping):
            raise RepairError(f"canary receipt fixed11 candidate map is missing: {symbol}")
        for field in ("candidate_sha256", "staged_sha256"):
            if not _is_sha256_text(expected_map_entry.get(field)) or str(expected_map_entry.get(field)) != str(record.get(field) or ""):
                raise RepairError(f"canary receipt fixed11 {field} mismatch: {symbol}")
        if str(expected_map_entry.get("first_dt") or "") != str(record.get("first_dt") or "") or str(expected_map_entry.get("last_dt") or "") != str(record.get("last_dt") or ""):
            raise RepairError(f"canary receipt fixed11 time range mismatch: {symbol}")
        if int(expected_map_entry.get("row_count") or 0) != int(record.get("row_count") or 0):
            raise RepairError(f"canary receipt fixed11 row count mismatch: {symbol}")
        _validate_real_tdx_evidence(
            record.get("endpoint_evidence") or [],
            symbol=symbol,
            start_dt=start_dt,
            end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
            cutoff_dt=cutoff_dt,
            normalized_digest=str(record.get("fetched_sha256") or ""),
        )
        if str(record.get("cutoff_dt") or "") != str(window.get("cutoff_dt") or "") or str(record.get("last_dt") or "") != str(window.get("cutoff_dt") or ""):
            raise RepairError(f"canary receipt cutoff binding mismatch: {symbol}")
        staged_rows = _raw_cache_rows(staged)
        if len(staged_rows) != int(record.get("row_count") or 0):
            raise RepairError(f"canary receipt staged row count mismatch: {symbol}")
        validated = _strict_replacement_rows(
            staged_rows,
            base_level=str(plan.get("base_level") or "5M"),
            start_dt=start_dt,
            end_dt_exclusive=cutoff_dt + timedelta(minutes=5),
            min_rows=int(plan.get("min_rows") or 0),
            cutoff_dt=cutoff_dt,
            calendar=calendar,
        )
        if len(validated) != int(record.get("row_count") or 0):
            raise RepairError(f"canary receipt staged validation count mismatch: {symbol}")
        old_view = _trusted_cache_view(
            _raw_cache_rows(original),
            base_level=str(plan.get("base_level") or "5M"),
            cutoff_dt=cutoff_dt,
            calendar=calendar,
            symbol=symbol,
            source_sha256=str(record.get("original_sha256") or ""),
            expected_removed=record.get("removed_legacy_13_00") or [],
        )
        baseline = [dict(row) for row in old_view.get("validated_rows") or []]
        if len(validated) < len(baseline) or _canonical_json([_canonical_row_projection(row) for row in validated[:len(baseline)]]) != _canonical_json([_canonical_row_projection(row) for row in baseline]):
            raise RepairError(f"canary receipt historical baseline changed: {symbol}")
        old_last = parse_datetime(baseline[-1].get("time")) if baseline else None
        if old_last is None or any(parse_datetime(row.get("time")) <= old_last for row in validated[len(baseline):]):
            raise RepairError(f"canary receipt candidate contains historical overlap: {symbol}")
        if str(record.get("candidate_sha256") or "") != str(record.get("staged_sha256") or "") or not _file_has_sha(staged, str(record.get("candidate_sha256") or "")):
            raise RepairError(f"canary receipt candidate SHA mismatch: {symbol}")
    candidate_merge_body = [
        {"symbol": str(item.get("symbol") or ""), "candidate_sha256": str(item.get("candidate_sha256") or ""), "historical_values_adopted": 0}
        for item in selected
    ]
    expected_merge = _sha256_bytes(_canonical_json(candidate_merge_body).encode("utf-8"))
    if str(receipt.get("candidate_merge_digest") or "") != expected_merge:
        raise RepairError("canary receipt candidate merge digest mismatch")
    if str(audit.get("candidate_merge_digest") or "") != expected_merge:
        raise RepairError("canary audit candidate merge digest mismatch")
    if sorted(str(symbol) for symbol in receipt_fixed_map) != sorted(str(item.get("symbol") or "") for item in selected):
        raise RepairError("canary fixed11 candidate map symbol set mismatch")
    if int(receipt.get("historical_values_adopted") or 0) != 0:
        raise RepairError("canary receipt adopted historical values")
    return dict(receipt)


def _write_apply_failure(plan: Mapping[str, Any], *, manifest_path: Path, exc: BaseException, network_called: bool) -> None:
    payload = _manifest_defaults(plan, mode="apply", manifest_path=manifest_path)
    payload.update({
        "status": "FAILED",
        "completed_at": iso_now(),
        "network_called": bool(network_called),
        "error_type": type(exc).__name__,
        "error": str(exc),
    })
    try:
        _atomic_json(manifest_path, payload)
    except Exception:
        pass


def _apply_offline_repair(
    plan: Mapping[str, Any],
    *,
    manifest_path: str | Path,
    staging_root: str | Path,
    quarantine_root: str | Path,
    lock_path: str | Path,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    min_rows: int = 800,
) -> dict[str, Any]:
    """Promote the v4 offline sentinel candidates under the existing journal."""

    _validate_plan_digest(plan)
    roots = _validate_plan_paths(
        plan,
        manifest_path=manifest_path,
        staging_root=staging_root,
        quarantine_root=quarantine_root,
        lock_path=lock_path,
    )
    strict = bool(plan.get("strict_source"))
    transaction_path = _lexical_path if strict else _resolve_path
    level = str(plan.get("base_level") or "5M").upper()
    window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
    if strict:
        expected_start = datetime.fromisoformat(str(window.get("start_dt") or ""))
        expected_cutoff = datetime.fromisoformat(str(window.get("cutoff_dt") or ""))
        expected_end = datetime.fromisoformat(str(window.get("end_dt_exclusive") or ""))
        if start_dt != expected_start or end_dt_exclusive != expected_end or int(min_rows) != int(plan.get("min_rows") or 0):
            raise RepairError("offline apply arguments differ from immutable source plan")
        start_dt, cutoff_dt, end_dt_exclusive = expected_start, expected_cutoff, expected_end
    else:
        cutoff_dt = datetime.fromisoformat(str(window.get("cutoff_dt"))) if window.get("cutoff_dt") else end_dt_exclusive - timedelta(minutes=5)
    targets = [dict(item) for item in plan.get("targets") or [] if isinstance(item, Mapping)]
    apply_targets, deferred_targets = _offline_target_lists(plan)
    if not targets or len(apply_targets) + len(deferred_targets) != len(targets):
        raise RepairError("offline apply plan target split is incomplete")
    if _active_cache_count(roots["cache_root"], level) - len(apply_targets) < 1:
        raise RepairError("refusing offline repair that would remove the entire active cache")
    lock_entry = _lexical_path(CLI_CANONICAL_LOCK) if strict else roots["lock_path"]
    if strict:
        _validate_no_reparse_components(lock_entry, label="offline apply lock")
    with RunLock(lock_entry):
        if strict:
            recovery_roots = _validate_recovery_canonical_roots(plan)
            roots = {**roots, **recovery_roots}
        path = roots["manifest_path"]
        staging = roots["staging_root"]
        quarantine = roots["quarantine_root"]
        journal_path = roots["journal_path"]
        if journal_path.is_file():
            recover_repair_journal(journal_path, lock_path=roots["lock_path"], lock_held=True)
        if path.is_file():
            prior = _load_json(path)
            if isinstance(prior, Mapping) and str(prior.get("status") or "").upper() == "APPLIED":
                if str(prior.get("plan_digest") or "") != str(plan.get("plan_digest") or ""):
                    raise RepairError("APPLIED offline manifest plan_digest differs from requested plan")
                if strict:
                    _strict_validate_manifest_payload(prior, plan, roots, require_post_sha=True)
                drift = [
                    str(item.get("cache_path") or "")
                    for item in prior.get("targets") or []
                    if isinstance(item, Mapping)
                    and not _file_has_sha(transaction_path(str(item.get("cache_path") or "")), str(item.get("post_sha256") or item.get("original_sha256") or ""))
                ]
                if not drift:
                    return dict(prior)
                raise RepairError("offline APPLIED manifest active cache SHA drifted or is missing")
        if strict:
            _validate_strict_apply_plan(plan, check_live_targets=True)
            canary_receipt = _validate_canary_receipt(plan)
            calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
            expected_calendar_sha = str(plan.get("calendar_sha256") or "").lower()
            if not _file_has_sha(calendar_path, expected_calendar_sha):
                raise RepairError("offline apply calendar path/SHA drift")
            calendar = TradingCalendar(str(calendar_path))
        else:
            canary_receipt = None
            calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
            calendar = TradingCalendar(str(calendar_path)) if calendar_path.is_file() else TradingCalendar(str(DEFAULT_CALENDAR))
        _ensure_source_authorization_shas(plan)
        _ensure_target_shas(plan)
        records: list[dict[str, Any]] = []
        mutation_records: list[dict[str, Any]] = []
        stage_paths: dict[str, Path] = {}
        try:
            for target in targets:
                symbol = str(target.get("symbol") or "")
                old_path = transaction_path(str(target.get("cache_path") or ""))
                original_sha = _sha256_file(old_path)
                if original_sha != str(target.get("original_sha256") or "").lower():
                    raise RepairError(f"offline apply source cache SHA drift: {symbol}")
                candidate, view, summary = _offline_prepare_target(
                    target,
                    _raw_cache_rows(old_path),
                    base_level=level,
                    start_dt=start_dt,
                    cutoff_dt=cutoff_dt,
                    min_rows=int(min_rows),
                    calendar=calendar,
                )
                first_dt = parse_datetime(view["validated_rows"][0].get("time"))
                last_dt = parse_datetime(view["validated_rows"][-1].get("time"))
                no_mutation = candidate is None
                record: dict[str, Any] = {
                    "symbol": symbol,
                    "classification": str(target.get("classification") or ""),
                    "status": "no_mutation_required" if no_mutation else "validated",
                    "mutation_status": str(summary.get("mutation_status") or "MUTATE_SENTINEL_OFFLINE"),
                    "no_mutation_required": no_mutation,
                    "cache_path": str(old_path),
                    "original_path": str(old_path),
                    "original_exists": True,
                    "original_sha256": original_sha,
                    "before_sha256": original_sha,
                    "active_pre_sha256": original_sha,
                    "active_post_sha256": original_sha if no_mutation else "",
                    "row_count": len(view["validated_rows"]),
                    "first_dt": first_dt.isoformat() if first_dt else "",
                    "last_dt": last_dt.isoformat() if last_dt else "",
                    "cutoff_dt": cutoff_dt.isoformat(),
                    "removed_legacy_13_00": list(target.get("removed_legacy_13_00") or []),
                    "overlap_diff_summary": summary,
                    "rejected_rows": [],
                    "endpoint_evidence": [],
                    "historical_values_adopted": 0,
                    "network_called": False,
                    "quarantine_path": "",
                    "staged_path": "",
                    "staged_exists": False,
                    "staged_sha256": "",
                    "candidate_sha256": original_sha if no_mutation else "",
                    "replacement_sha256": original_sha if no_mutation else "",
                    "post_sha256": original_sha if no_mutation else "",
                    "source_inventory_sha256": str(target.get("source_inventory_sha256") or ""),
                }
                if not no_mutation:
                    stage_result = write_cached_klines(
                        staging,
                        symbol,
                        candidate or [],
                        base_level=level,
                        bar_time_semantics="end",
                        market="cn_sh_sz",
                    )
                    stage_path = transaction_path(stage_result)
                    _validate_no_reparse_components(stage_path, label=f"offline apply staging:{symbol}")
                    loaded = load_cached_klines(staging, symbol, level, bar_time_semantics="end", market="cn_sh_sz")
                    _validate_offline_candidate_rows(
                        loaded,
                        base_level=level,
                        start_dt=start_dt,
                        cutoff_dt=cutoff_dt,
                        min_rows=int(min_rows),
                        calendar=calendar,
                        symbol=symbol,
                    )
                    staged_sha = _sha256_file(stage_path)
                    record.update({
                        "staged_path": str(stage_path),
                        "staged_exists": True,
                        "staged_sha256": staged_sha,
                        "candidate_sha256": staged_sha,
                        "replacement_sha256": staged_sha,
                        "post_sha256": staged_sha,
                        "staged_row_count": len(loaded),
                        "staged_first_dt": parse_datetime(loaded[0].get("time")).isoformat() if loaded else "",
                        "staged_last_dt": parse_datetime(loaded[-1].get("time")).isoformat() if loaded else "",
                    })
                    stage_paths[symbol] = stage_path
                    mutation_records.append(record)
                records.append(record)
            if strict and canary_receipt is not None:
                expected_map = canary_receipt.get("offline_target_map")
                if not isinstance(expected_map, Mapping):
                    raise RepairError("offline canary target map is missing before apply")
                actual_map = _offline_target_map(records)
                for symbol, expected_entry in expected_map.items():
                    actual_entry = actual_map.get(str(symbol))
                    if not isinstance(actual_entry, Mapping) or str(actual_entry.get("candidate_sha256") or "") != str(expected_entry.get("candidate_sha256") or ""):
                        raise RepairError(f"offline apply candidate differs from canary receipt: {symbol}")
            candidate_merge_digest = _offline_candidate_merge_digest(records)
            audit_payload = {
                "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
                "status": "APPLY_AUDIT",
                "plan_digest": str(plan.get("plan_digest") or ""),
                "repair_policy": REPAIR_POLICY,
                "repair_policy_revision": REPAIR_POLICY_REVISION,
                "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
                "offline_repair": True,
                "network_called": False,
                "apply_target_count": len(apply_targets),
                "deferred_clean_target_count": len(deferred_targets),
                "mutation_target_count": len(mutation_records),
                "no_mutation_target_count": len(deferred_targets),
                "candidate_merge_digest": candidate_merge_digest,
                "historical_values_adopted": 0,
                "offline_target_map": _offline_target_map(records),
                "targets": records,
                "evidence": [],
                "created_at": iso_now(),
            }
            audit_sha = _sha256_bytes(_canonical_json(audit_payload).encode("utf-8"))
            audit_payload["audit_sha256"] = audit_sha
            _atomic_json(_apply_audit_path(plan), audit_payload)
            journal_targets: list[dict[str, Any]] = []
            for target in mutation_records:
                item = dict(target)
                quarantine_path, _staged = _journal_target_paths(target, level=level, quarantine_root=quarantine, strict=strict)
                item["quarantine_path"] = str(quarantine_path)
                journal_targets.append(item)
                target["quarantine_path"] = str(quarantine_path)
            manifest_payload = _manifest_defaults(plan, mode="apply", manifest_path=path)
            manifest_payload.update({
                "status": "APPLYING",
                "network_called": False,
                "start_dt": start_dt.isoformat(),
                "end_dt_exclusive": end_dt_exclusive.isoformat(),
                "cutoff_dt": cutoff_dt.isoformat(),
                "min_rows": int(min_rows),
                "targets": records,
                "journal_path": str(journal_path),
                "roots": {key: str(value) for key, value in roots.items()},
                "audit_sha256": audit_sha,
                "candidate_merge_digest": candidate_merge_digest,
                "canary_audit_sha256": str((canary_receipt or {}).get("audit_sha256") or ""),
                "canary_candidate_merge_digest": str((canary_receipt or {}).get("candidate_merge_digest") or ""),
                "historical_values_adopted": 0,
                "offline_target_map": _offline_target_map(records),
            })
            journal = _new_journal(
                plan,
                operation="apply",
                manifest_path=path,
                roots=roots,
                targets=journal_targets,
                manifest_payload=manifest_payload,
            )
            journal = _save_journal(journal_path, journal, phase="PREPARED", status="PREPARED")
            cache_level_root = transaction_path(roots["cache_root"] / level)
            quarantine_level_root = transaction_path(roots["quarantine_root"] / level)
            _validate_no_reparse_components(cache_level_root, label="offline apply cache root")
            _validate_no_reparse_components(quarantine_level_root, label="offline apply quarantine root")
            for index, record in enumerate(journal["targets"]):
                active = transaction_path(str(record.get("cache_path") or ""))
                quarantine_path = transaction_path(str(record.get("quarantine_path") or ""))
                staged = transaction_path(str(record.get("staged_path") or ""))
                before = str(record.get("before_sha256") or "")
                replacement_sha = str(record.get("replacement_sha256") or "")
                _validate_lexical_containment(active, cache_level_root, label="offline apply active")
                _validate_lexical_containment(quarantine_path, quarantine_level_root, label="offline apply quarantine")
                quarantine_path.parent.mkdir(parents=True, exist_ok=True)
                if quarantine_path.exists():
                    raise RepairError(f"offline quarantine target already exists: {quarantine_path}")
                record["phase"] = "QUARANTINE_PENDING"
                journal = _save_journal(journal_path, journal, phase="IN_PROGRESS", status="IN_PROGRESS")
                _safe_replace(active, quarantine_path, expected_sha=before, destination_root=quarantine_level_root, label=f"offline apply quarantine:{active.name}")
                record["phase"] = "QUARANTINED"
                journal = _save_journal(journal_path, journal, phase="IN_PROGRESS", status="IN_PROGRESS")
                record["phase"] = "REPLACEMENT_PENDING"
                journal = _save_journal(journal_path, journal, phase="IN_PROGRESS", status="IN_PROGRESS")
                _safe_replace(staged, active, expected_sha=replacement_sha, destination_root=cache_level_root, label=f"offline apply replacement:{active.name}")
                if not _file_has_sha(active, replacement_sha):
                    raise RepairError(f"offline replacement SHA mismatch: {active}")
                record["phase"] = "REPLACED"
                record["active_post_sha256"] = replacement_sha
                for item in mutation_records:
                    if str(item.get("symbol") or "") == str(record.get("symbol") or ""):
                        item["active_post_sha256"] = replacement_sha
                        item["post_sha256"] = replacement_sha
                        item["quarantine_path"] = str(quarantine_path)
                        break
                journal = _save_journal(journal_path, journal, phase="IN_PROGRESS", status="IN_PROGRESS")
            payload = _manifest_defaults(plan, mode="apply", manifest_path=path)
            payload.update({
                "status": "APPLIED",
                "completed_at": iso_now(),
                "network_called": False,
                "start_dt": start_dt.isoformat(),
                "end_dt_exclusive": end_dt_exclusive.isoformat(),
                "cutoff_dt": cutoff_dt.isoformat(),
                "min_rows": int(min_rows),
                "targets": records,
                "journal_path": str(journal_path),
                "roots": {key: str(value) for key, value in roots.items()},
                "audit_sha256": audit_sha,
                "candidate_merge_digest": candidate_merge_digest,
                "canary_audit_sha256": str((canary_receipt or {}).get("audit_sha256") or ""),
                "canary_candidate_merge_digest": str((canary_receipt or {}).get("candidate_merge_digest") or ""),
                "historical_values_adopted": 0,
                "offline_target_map": _offline_target_map(records),
            })
            journal = _save_journal(journal_path, journal, phase="MANIFEST_PENDING", status="MANIFEST_PENDING")
            _atomic_json(path, payload)
            _save_journal(journal_path, journal, phase="COMMITTED", status="COMMITTED")
            return payload
        except Exception as exc:
            if journal_path.is_file():
                try:
                    loaded = _load_json(journal_path)
                    if isinstance(loaded, Mapping) and str(loaded.get("status") or "").upper() not in {"COMMITTED", "FAILED"}:
                        phase = str(loaded.get("phase") or "").upper()
                        if phase != "MANIFEST_PENDING":
                            _rollback_apply_journal(journal_path, loaded)
                except Exception:
                    pass
            for stage_path in stage_paths.values():
                try:
                    _remove_if_exists(stage_path)
                except RepairError:
                    pass
            _write_apply_failure(plan, manifest_path=path, exc=exc, network_called=False)
            raise


def apply_repair(
    plan: Mapping[str, Any],
    *,
    manifest_path: str | Path,
    staging_root: str | Path,
    quarantine_root: str | Path,
    lock_path: str | Path,
    start_dt: datetime,
    end_dt_exclusive: datetime,
    min_rows: int = 800,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Fetch, validate, and atomically promote every target under a journal."""
    if _offline_plan_enabled(plan):
        if fetcher is not None:
            raise RepairError("offline apply forbids custom fetcher")
        return _apply_offline_repair(
            plan,
            manifest_path=manifest_path,
            staging_root=staging_root,
            quarantine_root=quarantine_root,
            lock_path=lock_path,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            min_rows=min_rows,
        )
    _validate_plan_digest(plan)
    if bool(plan.get("strict_source")) and fetcher is not None:
        raise RepairError("strict production apply forbids custom fetcher")
    canary_receipt: Mapping[str, Any] | None = None
    roots = _validate_plan_paths(
        plan,
        manifest_path=manifest_path,
        staging_root=staging_root,
        quarantine_root=quarantine_root,
        lock_path=lock_path,
    )
    path = roots["manifest_path"]
    root = roots["cache_root"]
    staging = roots["staging_root"]
    quarantine = roots["quarantine_root"]
    journal_path = roots["journal_path"]
    level = str(plan.get("base_level") or "5M").upper()
    strict = bool(plan.get("strict_source"))
    transaction_path = _lexical_path if strict else _resolve_path
    if strict:
        window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
        expected_start = datetime.fromisoformat(str(window.get("start_dt")))
        expected_cutoff = datetime.fromisoformat(str(window.get("cutoff_dt")))
        expected_end = datetime.fromisoformat(str(window.get("end_dt_exclusive") or ""))
        if start_dt != expected_start or end_dt_exclusive != expected_end or int(min_rows) != int(plan.get("min_rows") or 0):
            raise RepairError("apply arguments differ from immutable source plan")
        start_dt = expected_start
        cutoff_dt = expected_cutoff
        calendar = None
    else:
        cutoff_dt = None
        calendar = None
    targets = [dict(item) for item in plan.get("targets") or []]
    if not targets:
        raise RepairError("repair plan has no targets")
    # A strict apply always acquires the independently anchored production
    # lock before inspecting/recovering a journal.  Do not let a forged plan
    # redirect the lock itself; the recovery-only topology gate runs inside
    # this canonical lock and then replaces the provisional path view.
    lock_entry = _lexical_path(CLI_CANONICAL_LOCK) if strict else roots["lock_path"]
    if strict:
        _validate_no_reparse_components(lock_entry, label="strict apply lock")
    with RunLock(lock_entry):
        if strict:
            recovery_roots = _validate_recovery_canonical_roots(plan)
            roots = {**roots, **recovery_roots}
            path = roots["manifest_path"]
            root = roots["cache_root"]
            staging = roots["staging_root"]
            quarantine = roots["quarantine_root"]
            journal_path = roots["journal_path"]
        # Recovery and manifest re-entry handling are one serialized critical
        # section.  A caller must not inspect live cache state before an
        # interrupted QUARANTINED/REPLACED/MANIFEST_PENDING transaction has
        # been reconciled.
        if journal_path.is_file():
            recover_repair_journal(
                journal_path,
                lock_path=roots["lock_path"],
                lock_held=True,
            )
        if path.is_file():
            prior = _load_json(path)
            if isinstance(prior, Mapping) and str(prior.get("status") or "").upper() == "APPLIED":
                if strict:
                    _strict_validate_manifest_payload(prior, plan, roots, require_post_sha=True)
                prior_plan_digest = str(prior.get("plan_digest") or "")
                if prior_plan_digest != str(plan.get("plan_digest") or ""):
                    raise RepairError("APPLIED manifest plan_digest differs from requested plan")
                def _target_identity(item: Mapping[str, Any]) -> tuple[str, str, str]:
                    return (
                        str(item.get("symbol") or ""),
                        str(item.get("cache_path") or ""),
                        str(item.get("original_sha256") or ""),
                    )
                prior_targets = {
                    _target_identity(item): item
                    for item in prior.get("targets") or []
                    if isinstance(item, Mapping)
                }
                current_targets = {
                    _target_identity(item): item
                    for item in targets
                    if isinstance(item, Mapping)
                }
                if set(prior_targets) != set(current_targets):
                    raise RepairError("APPLIED manifest target set differs from requested plan")
                if strict:
                    if _canonical_json(prior.get("source_authorization") or {}) != _canonical_json(plan.get("source_authorization") or {}):
                        raise RepairError("APPLIED manifest source authorization differs from requested plan")
                    if _canonical_json(prior.get("roots") or {}) != _canonical_json({key: str(value) for key, value in roots.items()}):
                        raise RepairError("APPLIED manifest roots differ from requested plan")
                    if _canonical_json(prior.get("removed_legacy_13_00") or {}) != _canonical_json(plan.get("removed_legacy_13_00") or {}):
                        raise RepairError("APPLIED manifest legacy 13:00 removal binding differs from requested plan")
                for identity, prior_target in prior_targets.items():
                    declared_post = str(prior_target.get("post_sha256") or "")
                    requested_post = str(current_targets[identity].get("post_sha256") or "")
                    if requested_post and requested_post != declared_post:
                        raise RepairError("APPLIED manifest target post-SHA differs from requested plan")
                drift = [
                    str(target.get("cache_path") or "")
                    for target in prior.get("targets") or []
                    if not _file_has_sha(transaction_path(str(target.get("cache_path") or "")), str(target.get("post_sha256") or ""))
                ]
                if not drift:
                    return dict(prior)
                raise RepairError("repair manifest is APPLIED but active cache SHA drifted or is missing")
        if strict:
            # Only a post-recovery, non-APPLIED transaction may validate the
            # source cache against the immutable authorization.  Receipt
            # validation is equally lock-bound so an interrupted swap cannot
            # race the pre-apply identity checks.
            _validate_strict_apply_plan(plan, check_live_targets=True)
            calendar_path = transaction_path(str(plan.get("calendar_path") or DEFAULT_CALENDAR))
            expected_calendar_sha = str(plan.get("calendar_sha256") or "").lower()
            if not expected_calendar_sha or not _file_has_sha(calendar_path, expected_calendar_sha):
                raise RepairError("immutable calendar path/SHA drift")
            calendar = TradingCalendar(str(calendar_path))
            canary_receipt = _validate_canary_receipt(plan)
        if _active_cache_count(root, level) - len(targets) < 1:
            raise RepairError("refusing repair that would remove the entire active cache")
        network_called = False
        staged_targets: list[dict[str, Any]] = []
        stage_paths: dict[str, Path] = {}
        apply_audit_records: list[dict[str, Any]] = []
        apply_evidence: list[dict[str, Any]] = []

        def apply_evidence_sink(item: Mapping[str, Any]) -> None:
            apply_evidence.append(dict(item))

        try:
            _ensure_source_authorization_shas(plan)
            _ensure_target_shas(plan)
            for target in targets:
                symbol = str(target["symbol"])
                old_path = transaction_path(str(target["cache_path"]))
                old_rows = _raw_cache_rows(old_path)
                if not old_rows:
                    raise RepairError(f"trusted cache rows are unreadable: {old_path}")
                overlap_old_rows: Sequence[Mapping[str, Any]] = old_rows
                old_view: Mapping[str, Any] | None = None
                if strict:
                    old_view = _trusted_cache_view(
                        old_rows,
                        base_level=level,
                        cutoff_dt=cutoff_dt,
                        calendar=calendar,
                        symbol=symbol,
                        source_sha256=str(target.get("original_sha256") or ""),
                        expected_removed=target.get("removed_legacy_13_00") or [],
                    )
                    overlap_old_rows = old_view["canonical_rows"]
                network_called = True
                fetched = fetch_symbol_klines(
                    symbol=symbol,
                    base_level=level,
                    start_dt=start_dt,
                    end_dt_exclusive=end_dt_exclusive,
                    data_source="tdx",
                    market="cn_sh_sz",
                    fetcher=fetcher,
                    evidence_sink=apply_evidence_sink,
                )
                fetched_sha = _rows_digest(fetched)
                if strict:
                    target_evidence = _bind_real_tdx_evidence(
                        apply_evidence,
                        symbol=symbol,
                        start_dt=start_dt,
                        end_dt_exclusive=end_dt_exclusive,
                        cutoff_dt=cutoff_dt,
                        normalized_digest=fetched_sha,
                    )
                    _validate_real_tdx_evidence(
                        target_evidence,
                        symbol=symbol,
                        start_dt=start_dt,
                        end_dt_exclusive=end_dt_exclusive,
                        cutoff_dt=cutoff_dt,
                        normalized_digest=fetched_sha,
                    )
                if strict:
                    replacement, rejected_rows = _prepare_policy_fetched_rows(
                        fetched,
                        base_level=level,
                        start_dt=start_dt,
                        end_dt_exclusive=end_dt_exclusive,
                        min_rows=min_rows,
                        cutoff_dt=cutoff_dt,
                        calendar=calendar,
                    )
                    overlap_diff = _collect_overlap_differences(overlap_old_rows, replacement)
                    replacement = _merge_preserved_candidate_rows(
                        old_view or {},
                        replacement,
                        base_level=level,
                        start_dt=start_dt,
                        cutoff_dt=cutoff_dt,
                        min_rows=min_rows,
                        calendar=calendar,
                    )
                else:
                    replacement = _strict_replacement_rows(
                        fetched,
                        base_level=level,
                        start_dt=start_dt,
                        end_dt_exclusive=end_dt_exclusive,
                        min_rows=min_rows,
                        cutoff_dt=cutoff_dt,
                        calendar=calendar,
                    )
                    rejected_rows = []
                    overlap_diff = None
                stage_result = write_cached_klines(
                    staging,
                    symbol,
                    replacement,
                    base_level=level,
                    bar_time_semantics="end",
                    market="cn_sh_sz",
                )
                stage_path = transaction_path(stage_result)
                _validate_no_reparse_components(stage_path, label=f"apply staging:{symbol}")
                # Re-read the complete staged view through the production
                # loader before any swap; this catches metadata/parser drift.
                staged_view = load_cached_klines(staging, symbol, level, bar_time_semantics="end", market="cn_sh_sz")
                if len(staged_view) != len(replacement):
                    raise RepairError(f"staged replacement row count changed: {symbol}")
                for row in staged_view:
                    row_symbol = str(row.get("symbol") or "").strip()
                    if row_symbol and normalize_cn_symbol(row_symbol) != symbol:
                        raise RepairError(f"replacement symbol mismatch: {symbol}")
                stage_paths[symbol] = stage_path
                target["staged_path"] = str(stage_path)
                target["staged_sha256"] = _sha256_file(stage_path)
                target["staged_row_count"] = len(staged_view)
                staged_first_dt = parse_datetime(staged_view[0].get("time")) if staged_view else None
                staged_last_dt = parse_datetime(staged_view[-1].get("time")) if staged_view else None
                if strict:
                    target["fetched_sha256"] = fetched_sha
                    target["candidate_sha256"] = _sha256_file(stage_path)
                    target["active_pre_sha256"] = str(target.get("original_sha256") or "")
                    target["active_post_sha256"] = ""
                    target["overlap_diff_summary"] = overlap_diff
                    target["rejected_rows"] = rejected_rows
                    target["endpoint_evidence"] = [dict(item) for item in apply_evidence if str(item.get("symbol") or "") == symbol]
                    target["staged_first_dt"] = staged_first_dt.isoformat() if staged_first_dt else ""
                    target["staged_last_dt"] = staged_last_dt.isoformat() if staged_last_dt else ""
                    target["historical_values_adopted"] = 0
                    if canary_receipt is not None:
                        receipt_fixed_map = canary_receipt.get("fixed11_candidate_map")
                        if not isinstance(receipt_fixed_map, Mapping):
                            raise RepairError("canary receipt fixed11 candidate map is missing before apply")
                        expected_map_entry = receipt_fixed_map.get(symbol)
                        if isinstance(expected_map_entry, Mapping):
                            comparisons = {
                                "candidate_sha256": str(target.get("candidate_sha256") or ""),
                                "staged_sha256": str(target.get("staged_sha256") or ""),
                                "first_dt": staged_first_dt.isoformat() if staged_first_dt else "",
                                "last_dt": staged_last_dt.isoformat() if staged_last_dt else "",
                                "row_count": int(target.get("staged_row_count") or 0),
                            }
                            for field, actual in comparisons.items():
                                if str(expected_map_entry.get(field) or "") != str(actual):
                                    raise RepairError(
                                        f"apply candidate differs from canary fixed11 receipt: {symbol} {field}; rerun canary"
                                    )
                staged_targets.append(target)
            audit_sha = ""
            candidate_merge_digest = ""
            if strict:
                candidate_merge_body = [
                    {
                        "symbol": str(item.get("symbol") or ""),
                        "candidate_sha256": str(item.get("candidate_sha256") or ""),
                        "historical_values_adopted": 0,
                    }
                    for item in staged_targets
                ]
                candidate_merge_digest = _sha256_bytes(_canonical_json(candidate_merge_body).encode("utf-8"))
                canary_fixed11_candidate_map = dict((canary_receipt or {}).get("fixed11_candidate_map") or {})
                fixed11_candidate_map = _fixed11_candidate_map(
                    staged_targets,
                    symbols=canary_fixed11_candidate_map.keys(),
                )
                for symbol, expected_entry in canary_fixed11_candidate_map.items():
                    actual_entry = fixed11_candidate_map.get(str(symbol))
                    if not isinstance(actual_entry, Mapping) or _canonical_json(actual_entry) != _canonical_json(expected_entry):
                        raise RepairError(f"apply fixed11 candidate map differs from canary receipt: {symbol}; rerun canary")
                audit_payload = {
                    "schema_version": CANARY_RECEIPT_SCHEMA_VERSION,
                    "status": "APPLY_AUDIT",
                    "plan_digest": str(plan.get("plan_digest") or ""),
                    "repair_policy": REPAIR_POLICY,
                    "repair_policy_revision": REPAIR_POLICY_REVISION,
                    "candidate_merge_revision": REPAIR_CANDIDATE_MERGE_REVISION,
                    "candidate_merge_digest": candidate_merge_digest,
                    "historical_values_adopted": 0,
                    "fixed11_candidate_map": fixed11_candidate_map,
                    "canary_fixed11_candidate_map": canary_fixed11_candidate_map,
                    "targets": staged_targets,
                    "evidence": apply_evidence,
                    "created_at": iso_now(),
                }
                audit_sha = _sha256_bytes(_canonical_json(audit_payload).encode("utf-8"))
                audit_payload["audit_sha256"] = audit_sha
                _atomic_json(_apply_audit_path(plan), audit_payload)
            journal_targets = []
            for staged_target in staged_targets:
                journal_target = dict(staged_target)
                quarantine_path, _staged_path = _journal_target_paths(
                    staged_target,
                    level=level,
                    quarantine_root=quarantine,
                    strict=strict,
                )
                journal_target["quarantine_path"] = str(quarantine_path)
                journal_target["post_sha256"] = str(staged_target.get("staged_sha256") or "")
                journal_targets.append(journal_target)
            journal_manifest_payload = _manifest_defaults(plan, mode="apply", manifest_path=path)
            journal_manifest_payload.update({
                "status": "APPLYING",
                "network_called": bool(network_called),
                "start_dt": start_dt.isoformat(),
                "end_dt_exclusive": end_dt_exclusive.isoformat(),
                "cutoff_dt": cutoff_dt.isoformat() if cutoff_dt else "",
                "min_rows": int(min_rows),
                "targets": journal_targets,
                "journal_path": str(journal_path),
                "roots": {key: str(value) for key, value in roots.items()},
                "audit_sha256": audit_sha,
                "candidate_merge_digest": candidate_merge_digest,
                "canary_audit_sha256": str((canary_receipt or {}).get("audit_sha256") or ""),
                "canary_candidate_merge_digest": str((canary_receipt or {}).get("candidate_merge_digest") or ""),
                "fixed11_candidate_map": fixed11_candidate_map if strict else {},
                "canary_fixed11_candidate_map": dict((canary_receipt or {}).get("fixed11_candidate_map") or {}) if strict else {},
                "historical_values_adopted": 0,
            })
            journal = _new_journal(
                plan,
                operation="apply",
                manifest_path=path,
                roots=roots,
                targets=staged_targets,
                manifest_payload=journal_manifest_payload,
            )
            journal = _save_journal(journal_path, journal, phase="PREPARED", status="PREPARED")
            transaction_path = _lexical_path if strict else _resolve_path
            quarantine_level_root = _lexical_path(quarantine / level) if strict else quarantine / level
            cache_level_root = _lexical_path(root / level) if strict else root / level
            _validate_no_reparse_components(quarantine_level_root, label="apply quarantine root")
            _validate_no_reparse_components(cache_level_root, label="apply cache root")
            for index, record in enumerate(journal["targets"]):
                target = staged_targets[index]
                active = transaction_path(record["cache_path"])
                quarantine_path = transaction_path(record["quarantine_path"])
                staged = transaction_path(record["staged_path"])
                before = str(record["before_sha256"])
                replacement_sha = str(record["replacement_sha256"])
                _validate_no_reparse_components(active, label=f"apply active:{active.name}")
                _validate_no_reparse_components(quarantine_path, label=f"apply quarantine:{quarantine_path.name}")
                _validate_no_reparse_components(staged, label=f"apply staging:{staged.name}")
                _validate_lexical_containment(quarantine_path, quarantine_level_root, label="apply quarantine destination")
                _validate_lexical_containment(active, cache_level_root, label="apply active destination")
                quarantine_path.parent.mkdir(parents=True, exist_ok=True)
                if quarantine_path.exists():
                    raise RepairError(f"quarantine target already exists: {quarantine_path}")
                record["phase"] = "QUARANTINE_PENDING"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                if not _file_has_sha(active, before):
                    raise RepairError(f"source_cache_sha_drift: {active}")
                _safe_replace(
                    active,
                    quarantine_path,
                    expected_sha=before,
                    destination_root=quarantine_level_root,
                    label=f"apply quarantine:{active.name}",
                )
                if not _file_has_sha(quarantine_path, before):
                    raise RepairError(f"quarantine SHA mismatch: {quarantine_path}")
                record["phase"] = "QUARANTINED"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                record["phase"] = "REPLACEMENT_PENDING"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                _safe_replace(
                    staged,
                    active,
                    expected_sha=replacement_sha,
                    destination_root=cache_level_root,
                    label=f"apply replacement:{active.name}",
                )
                if not _file_has_sha(active, replacement_sha):
                    raise RepairError(f"replacement SHA mismatch: {active}")
                record["phase"] = "REPLACED"
                record["active_post_sha256"] = replacement_sha
                target["quarantine_path"] = str(quarantine_path)
                target["post_sha256"] = replacement_sha
                target["active_post_sha256"] = replacement_sha
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
            payload = _manifest_defaults(plan, mode="apply", manifest_path=path)
            payload.update({
                "status": "APPLIED",
                "completed_at": iso_now(),
                "network_called": bool(network_called),
                "start_dt": start_dt.isoformat(),
                "end_dt_exclusive": end_dt_exclusive.isoformat(),
                "cutoff_dt": cutoff_dt.isoformat() if cutoff_dt else "",
                "min_rows": int(min_rows),
                "targets": targets,
                "journal_path": str(journal_path),
                "roots": {key: str(value) for key, value in roots.items()},
                "audit_sha256": audit_sha,
                "candidate_merge_digest": candidate_merge_digest,
                "canary_audit_sha256": str((canary_receipt or {}).get("audit_sha256") or ""),
                "canary_candidate_merge_digest": str((canary_receipt or {}).get("candidate_merge_digest") or ""),
                "fixed11_candidate_map": fixed11_candidate_map if strict else {},
                "canary_fixed11_candidate_map": dict((canary_receipt or {}).get("fixed11_candidate_map") or {}) if strict else {},
                "historical_values_adopted": 0,
            })
            journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="MANIFEST_PENDING", status="MANIFEST_PENDING")
            _atomic_json(path, payload)
            _save_journal(journal_path, journal, phase="COMMITTED", status="COMMITTED")
            return payload
        except Exception as exc:
            # A failure during staging has no journal; a failure after PREPARED
            # is recovered from the journal before the failure manifest is
            # written.  Never leave an APPLIED manifest for a partial swap.
            current_journal: Mapping[str, Any] | None = None
            if journal_path.is_file():
                try:
                    loaded = _load_json(journal_path)
                    if isinstance(loaded, Mapping) and str(loaded.get("status") or "").upper() not in {"COMMITTED", "FAILED"}:
                        current_journal = loaded
                        if strict:
                            _strict_validate_journal_records(loaded, plan=plan, roots=roots)
                        # Once every swap has verified its replacement SHA, a
                        # manifest-write failure is deliberately left in
                        # MANIFEST_PENDING so startup recovery can roll
                        # forward and publish APPLIED.  Earlier phases still
                        # roll back immediately.
                        phase = str(loaded.get("phase") or "").upper()
                        records = [item for item in loaded.get("targets") or [] if isinstance(item, Mapping)]
                        transaction_path = _lexical_path if strict else _resolve_path
                        all_replaced = all(
                            _file_has_sha(transaction_path(str(item.get("cache_path") or "")), str(item.get("replacement_sha256") or ""))
                            and _file_has_sha(transaction_path(str(item.get("quarantine_path") or "")), str(item.get("before_sha256") or ""))
                            for item in records
                        )
                        if phase != "MANIFEST_PENDING" and not all_replaced:
                            _rollback_apply_journal(journal_path, loaded)
                except Exception:
                    try:
                        if current_journal is not None:
                            _save_journal(journal_path, current_journal, phase="RECOVERY_REQUIRED", status="RECOVERY_REQUIRED")
                    except Exception:
                        pass
            for stage_path in stage_paths.values():
                try:
                    _remove_if_exists(stage_path)
                except RepairError:
                    pass
            _write_apply_failure(plan, manifest_path=path, exc=exc, network_called=network_called)
            raise


def rollback_repair(manifest_path: str | Path, *, lock_path: str | Path) -> dict[str, Any]:
    """Journalled, re-entrant restoration of quarantined originals."""
    path = _lexical_path(manifest_path)
    _validate_no_reparse_components(path, label="rollback manifest")
    payload = _load_json(path)
    if not isinstance(payload, Mapping):
        raise RepairError("repair manifest must be an object")
    manifest_plan = payload.get("plan")
    strict_roots: dict[str, Path] | None = None
    if isinstance(manifest_plan, Mapping) and bool(manifest_plan.get("strict_source")):
        _validate_plan_digest(manifest_plan)
        # Rollback/recovery must remain possible after the source run or
        # calendar has been archived.  Only the immutable recovery topology
        # is needed before the lock; fresh source/live authorization belongs
        # to a new apply transaction, not restoration of an old one.
        strict_roots = _validate_recovery_canonical_roots(manifest_plan)
        if path != strict_roots["manifest_path"]:
            raise RepairError("strict rollback manifest path is not the production manifest")
        if _lexical_path(lock_path) != strict_roots["lock_path"]:
            raise RepairError("strict rollback must use the production state lock")
    status = str(payload.get("status") or "").upper()
    roots = payload.get("roots") if isinstance(payload.get("roots"), Mapping) else {}
    cache_value = roots.get("cache_root") or payload.get("cache_root")
    if not cache_value:
        raise RepairError("repair manifest cache_root is missing")
    if strict_roots is not None:
        roots = dict(strict_roots)
        _strict_validate_manifest_payload(
            payload,
            manifest_plan,
            strict_roots,
            require_post_sha=True,
        )
    else:
        roots = _validate_non_overlapping_paths({
            "cache_root": cache_value,
            "staging_root": roots.get("staging_root") or path.parent / "staging",
            "quarantine_root": roots.get("quarantine_root") or path.parent / "quarantine",
            "manifest_path": path,
            "journal_path": payload.get("journal_path") or path.with_name(path.stem + ".journal.json"),
            "lock_path": lock_path,
        })
    journal_path = roots["journal_path"]
    lock_entry = strict_roots["lock_path"] if strict_roots is not None else roots["lock_path"]
    if strict_roots is not None:
        _validate_no_reparse_components(lock_entry, label="strict rollback lock")
    with RunLock(lock_entry):
        if journal_path.is_file():
            recover_repair_journal(
                journal_path,
                lock_path=lock_entry,
                lock_held=True,
            )
            payload = _load_json(path)
            if not isinstance(payload, Mapping):
                raise RepairError("recovered repair manifest must be an object")
            status = str(payload.get("status") or "").upper()
            if strict_roots is not None:
                _strict_validate_manifest_payload(
                    payload,
                    manifest_plan,
                    strict_roots,
                    require_post_sha=True,
                )
        transaction_path = _lexical_path if strict_roots is not None else _resolve_path
        if status == "ROLLED_BACK":
            for target in _rollback_mutation_targets(payload):
                active = transaction_path(str(target.get("cache_path") or ""))
                expected = str(target.get("original_sha256") or target.get("rollback_sha256") or "")
                if not _file_has_sha(active, expected):
                    raise RepairError(f"rolled-back manifest active cache is missing or drifted: {active}")
            return dict(payload)
        if status != "APPLIED":
            raise RepairError(f"rollback requires APPLIED manifest, got {status or 'missing'}")
        quarantine_level_root = transaction_path(roots["quarantine_root"] / str(payload.get("base_level") or "5M").upper())
        cache_level_root = transaction_path(roots["cache_root"] / str(payload.get("base_level") or "5M").upper())
        rollback_tmp_root = transaction_path(roots["staging_root"] / ".rollback")
        _validate_no_reparse_components(quarantine_level_root, label="rollback quarantine root")
        _validate_no_reparse_components(cache_level_root, label="rollback cache root")
        _validate_no_reparse_components(rollback_tmp_root, label="rollback temporary root")
        for target in _rollback_mutation_targets(payload):
            active = transaction_path(str(target.get("cache_path") or ""))
            quarantine = transaction_path(str(target.get("quarantine_path") or ""))
            _validate_no_reparse_components(active, label=f"rollback active:{active.name}")
            _validate_no_reparse_components(quarantine, label=f"rollback quarantine:{quarantine.name}")
            _validate_lexical_containment(active, cache_level_root, label="rollback active")
            _validate_lexical_containment(quarantine, quarantine_level_root, label="rollback quarantine")
            if active.exists() and not _file_has_sha(active, str(target.get("post_sha256") or "")):
                raise RepairError(f"rollback_sha_drift_or_missing: {active}")
            if not _file_has_sha(quarantine, str(target.get("original_sha256") or "")):
                raise RepairError(f"quarantine backup missing or drifted: {quarantine}")
        journal = _new_rollback_journal(payload, manifest_path=path, roots=roots)
        journal = _save_journal(journal_path, journal, phase="PREPARED", status="PREPARED")
        try:
            for record in journal["targets"]:
                active = transaction_path(record["cache_path"])
                quarantine = transaction_path(record["quarantine_path"])
                tmp = transaction_path(record["rollback_tmp_path"])
                before = str(record["before_sha256"])
                replacement = str(record["replacement_sha256"])
                _validate_no_reparse_components(active, label=f"rollback active:{active.name}")
                _validate_no_reparse_components(quarantine, label=f"rollback quarantine:{quarantine.name}")
                _validate_no_reparse_components(tmp, label=f"rollback temporary:{tmp.name}")
                _validate_lexical_containment(active, cache_level_root, label="rollback active")
                _validate_lexical_containment(quarantine, quarantine_level_root, label="rollback quarantine")
                _validate_lexical_containment(tmp, rollback_tmp_root, label="rollback temporary")
                tmp.parent.mkdir(parents=True, exist_ok=True)
                if not active.exists():
                    record["phase"] = "ACTIVE_MISSING_PENDING"
                    journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                    _safe_replace(
                        quarantine,
                        active,
                        expected_sha=before,
                        destination_root=cache_level_root,
                        label=f"rollback restore missing active:{active.name}",
                    )
                    if not _file_has_sha(active, before):
                        raise RepairError(f"rollback restored SHA mismatch: {active}")
                    record["phase"] = "RESTORED"
                    journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                    continue
                record["phase"] = "ACTIVE_MOVE_PENDING"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                _safe_replace(
                    active,
                    tmp,
                    expected_sha=replacement,
                    destination_root=rollback_tmp_root,
                    label=f"rollback move active:{active.name}",
                )
                if not _file_has_sha(tmp, replacement):
                    raise RepairError(f"rollback temporary SHA mismatch: {tmp}")
                record["phase"] = "ACTIVE_MOVED"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                record["phase"] = "RESTORE_PENDING"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
                _safe_replace(
                    quarantine,
                    active,
                    expected_sha=before,
                    destination_root=cache_level_root,
                    label=f"rollback restore:{active.name}",
                )
                if not _file_has_sha(active, before):
                    raise RepairError(f"rollback restored SHA mismatch: {active}")
                record["phase"] = "RESTORED"
                journal = _save_journal(journal_path, {**journal, "targets": journal["targets"]}, phase="IN_PROGRESS", status="IN_PROGRESS")
            journal = _save_journal(journal_path, journal, phase="MANIFEST_PENDING", status="MANIFEST_PENDING")
            updated = dict(payload)
            updated["status"] = "ROLLED_BACK"
            updated["rolled_back_at"] = iso_now()
            updated["targets"] = _merge_rollback_manifest_targets(payload, journal["targets"])
            _atomic_json(path, updated)
            journal = {
                **journal,
                "manifest_payload": updated,
                "manifest_payload_digest": _sha256_bytes(_canonical_json(updated).encode("utf-8")),
            }
            for record in journal["targets"]:
                _remove_if_exists(transaction_path(record.get("rollback_tmp_path") or ""))
            _save_journal(journal_path, journal, phase="COMMITTED", status="COMMITTED")
            return updated
        except Exception as exc:
            try:
                if journal_path.is_file():
                    current = _load_json(journal_path)
                    if isinstance(current, Mapping):
                        _reverse_rollback_journal(journal_path, current)
            except Exception:
                pass
            raise RepairError(f"rollback transaction failed: {exc}") from exc


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="repair-kline-cache")
    parser.add_argument("--source-run", type=Path, default=None)
    parser.add_argument("--plan", type=Path, default=None)
    parser.add_argument("--cache-root", type=Path, default=None)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--staging-root", type=Path, default=None)
    parser.add_argument("--quarantine-root", type=Path, default=None)
    parser.add_argument("--lock-path", type=Path, default=None)
    parser.add_argument("--state-root", type=Path, default=DEFAULT_STATE_ROOT)
    parser.add_argument("--base-level", default="5M")
    parser.add_argument("--lookback-days", type=int, default=365)
    parser.add_argument("--min-rows", type=int, default=800)
    parser.add_argument("--expected-count", type=int, default=DEFAULT_EXPECTED_COUNT)
    parser.add_argument("--expected-legacy-sentinel-count", type=int, default=DEFAULT_LEGACY_SENTINEL_COUNT)
    parser.add_argument("--expected-clean-prior-topup-count", type=int, default=DEFAULT_CLEAN_PRIOR_TOPUP_COUNT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--canary", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.apply and args.source_run is not None:
        raise RepairError("--apply accepts only an immutable --plan; do not provide --source-run")
    if args.apply and any(value is not None for value in (args.manifest, args.cache_root, args.staging_root, args.quarantine_root, args.lock_path)):
        raise RepairError("--apply accepts only --plan; root and manifest overrides are forbidden")
    if args.apply and (
        args.base_level != "5M"
        or args.lookback_days != 365
        or args.min_rows != 800
        or args.expected_count != DEFAULT_EXPECTED_COUNT
        or args.expected_legacy_sentinel_count != DEFAULT_LEGACY_SENTINEL_COUNT
        or args.expected_clean_prior_topup_count != DEFAULT_CLEAN_PRIOR_TOPUP_COUNT
        or _resolve_path(args.state_root) != _resolve_path(DEFAULT_STATE_ROOT)
    ):
        raise RepairError("--apply cannot override immutable plan parameters")
    if (args.apply or args.canary) and args.plan is None:
        raise RepairError("--apply/--canary requires --plan")
    if args.canary and any(value is not None for value in (args.source_run, args.cache_root, args.manifest, args.staging_root, args.quarantine_root, args.lock_path)):
        raise RepairError("--canary accepts only --plan; source/root overrides are forbidden")
    if args.dry_run and args.source_run is None:
        raise RepairError("--dry-run requires --source-run")
    if args.rollback and args.manifest is None and args.plan is None:
        raise RepairError("--rollback requires --manifest or --plan")
    if args.plan is not None:
        plan_path = args.plan.resolve()
    else:
        plan_path = None
    if args.apply or args.canary:
        plan_obj = _load_json(plan_path) if plan_path is not None else None
        if not isinstance(plan_obj, Mapping):
            raise RepairError("--plan must contain a JSON object")
        if bool(plan_obj.get("strict_source")) and plan_path != _canonical_plan_path():
            raise RepairError("strict --plan must be the canonical var/ops plan artifact")
        _validate_plan_digest(plan_obj)
        plan = dict(plan_obj)
        # Apply owns the canonical lock/recovery ordering.  Do not perform a
        # second topology read in the CLI before ``apply_repair`` acquires the
        # lock; canary is a fresh validation operation and retains its full
        # structural gate.
        if not args.apply:
            _validate_strict_apply_plan(plan, check_live_targets=False)
            _enforce_production_cli_roots(plan)
        if args.canary:
            payload = canary_repair(plan)
            if str(payload.get("status") or "").upper() != "CANARY_SUCCEEDED":
                raise RepairError(f"canary did not reach CANARY_SUCCEEDED: {payload.get('status')}")
            print(json.dumps({"ok": True, "status": payload["status"], "receipt": str(_canary_receipt_path(plan))}, ensure_ascii=False))
            return 0
        roots = _plan_roots(plan)
        manifest = roots["manifest_path"]
        lock_path = roots["lock_path"]
        # No CLI root/window/min_rows is allowed to override an immutable plan.
        window = plan.get("window") if isinstance(plan.get("window"), Mapping) else {}
        start_dt = datetime.fromisoformat(str(window.get("start_dt")))
        end_dt = datetime.fromisoformat(str(window.get("end_dt_exclusive") or window.get("cutoff_dt")))
        payload = apply_repair(
            plan,
            manifest_path=manifest,
            staging_root=roots["staging_root"],
            quarantine_root=roots["quarantine_root"],
            lock_path=lock_path,
            start_dt=start_dt,
            end_dt_exclusive=end_dt,
            min_rows=int(plan.get("min_rows") or 0),
        )
        if str(payload.get("status") or "").upper() != "APPLIED":
            raise RepairError(f"apply did not reach APPLIED: {payload.get('status')}")
        print(json.dumps({"ok": True, "status": payload["status"], "manifest": str(manifest)}, ensure_ascii=False))
        return 0
    plan_obj = None
    if args.rollback and args.plan is not None:
        plan_obj = _load_json(args.plan.resolve())
        if not isinstance(plan_obj, Mapping):
            raise RepairError("--plan must contain a JSON object")
        if bool(plan_obj.get("strict_source")) and args.plan.resolve() != _canonical_plan_path():
            raise RepairError("strict --plan must be the canonical var/ops plan artifact")
        _validate_plan_digest(plan_obj)
    manifest = (args.manifest or (plan_obj.get("roots", {}).get("manifest_path") if isinstance(locals().get("plan_obj"), Mapping) else None))
    if manifest is None:
        manifest = CLI_CANONICAL_MANIFEST
    manifest = manifest.resolve()
    if args.lock_path is None and manifest.is_file():
        try:
            existing = _load_json(manifest)
            existing_roots = existing.get("roots") if isinstance(existing, Mapping) else None
            lock_value = existing_roots.get("lock_path") if isinstance(existing_roots, Mapping) else None
        except RepairError:
            lock_value = None
    else:
        lock_value = None
    lock_path = (args.lock_path or lock_value or args.state_root / "a_share_daily_scan.lock").resolve()
    if args.rollback:
        payload = rollback_repair(manifest, lock_path=lock_path)
        if str(payload.get("status") or "").upper() != "ROLLED_BACK":
            raise RepairError(f"rollback did not reach ROLLED_BACK: {payload.get('status')}")
        print(json.dumps({"ok": True, "status": "ROLLED_BACK", "manifest": str(manifest)}, ensure_ascii=False))
        return 0
    plan = build_repair_plan(
        args.source_run,
        cache_root=args.cache_root or CLI_CANONICAL_CACHE_ROOT,
        base_level=args.base_level,
        expected_count=args.expected_count,
        expected_legacy_sentinel_count=args.expected_legacy_sentinel_count,
        expected_clean_prior_topup_count=args.expected_clean_prior_topup_count,
        state_root=args.state_root,
        manifest_path=manifest,
        staging_root=args.staging_root or CLI_CANONICAL_STAGING_ROOT,
        quarantine_root=args.quarantine_root or CLI_CANONICAL_QUARANTINE_ROOT,
        journal_path=CLI_CANONICAL_JOURNAL,
        lock_path=lock_path or CLI_CANONICAL_LOCK,
        lookback_days=args.lookback_days,
        min_rows=args.min_rows,
    )
    if args.dry_run:
        payload = dry_run_repair(plan, manifest_path=manifest)
        if str(payload.get("status") or "").upper() not in _TERMINAL_MANIFEST_STATUSES:
            raise RepairError(f"dry-run did not reach an explicit terminal status: {payload.get('status')}")
        if isinstance(payload.get("plan"), Mapping):
            _enforce_production_cli_roots(payload["plan"])
        print(json.dumps({"ok": True, "status": payload["status"], "manifest": str(manifest)}, ensure_ascii=False))
        return 0
    raise RepairError("one of --dry-run, --canary, --apply, or --rollback is required")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "DEFAULT_CLEAN_PRIOR_TOPUP_COUNT",
    "DEFAULT_EXPECTED_COUNT",
    "DEFAULT_LEGACY_SENTINEL_COUNT",
    "PRODUCTION_MIN_ROWS",
    "LEGACY_13_00_TIME",
    "CLI_CANONICAL_CACHE_ROOT",
    "CLI_CANONICAL_STATE_ROOT",
    "CLI_CANONICAL_STAGING_ROOT",
    "CLI_CANONICAL_QUARANTINE_ROOT",
    "CLI_CANONICAL_MANIFEST",
    "CLI_CANONICAL_PLAN",
    "CLI_CANONICAL_CANARY_RECEIPT",
    "CLI_CANONICAL_JOURNAL",
    "CLI_CANONICAL_LOCK",
    "REPAIR_SCHEMA_VERSION",
    "REPAIR_JOURNAL_SCHEMA_VERSION",
    "REPAIR_PLAN_SCHEMA_VERSION",
    "REPAIR_THREAT_MODEL",
    "RepairError",
    "authorize_source_run",
    "apply_repair",
    "canary_repair",
    "build_repair_plan",
    "classify_repair_target",
    "dry_run_repair",
    "rollback_repair",
    "recover_repair_journal",
    "select_invalid_kline_targets",
]
