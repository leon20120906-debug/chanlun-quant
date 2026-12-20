from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("A股分析与推送已停用。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""唯一的 A 股正式每日扫描生产入口。

Windows Task Scheduler 应只调用本文件；子扫描器永不直接发送 Telegram。
"""

import argparse
import csv
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
import os
import subprocess
import sys
import uuid
from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))
from _paths import OUTPUT_ROOT, REPO_ROOT, RUST_CORE_ROOT, VER5_RELEASE_ROOT, add_project_paths

add_project_paths()

from a_share_scanner.causal import daily_snapshot_causal_gate  # noqa: E402
from a_share_scanner.position_ledger import recheck_telegram_sell_holdings  # noqa: E402
from a_share_scanner.production_runtime import (  # noqa: E402
    ArtifactValidationError,
    CalendarDataError,
    LockHeldError,
    PROCESS_IDENTITY_VERIFIED_DEAD,
    ProcessTerminationUnconfirmed,
    RunLock,
    RunManifestStore,
    TradingCalendar,
    iso_now,
    now_shanghai,
    process_identity,
    run_process_with_timeout,
    sha256_file,
    validate_artifact,
    validate_artifacts,
)
from a_share_scanner.report import (  # noqa: E402
    REPORT_FIELDS,
    _flat_candidate,
    _target_display_values,
    _target_reference_price,
)
from a_share_scanner.run_revision import (  # noqa: E402
    EXPECTED_ENDPOINT_POLICY,
    EXPECTED_INCREMENTAL_SCOPE,
    EXPECTED_RULESET,
    RunRevisionMismatch,
    capture_run_revision,
    load_run_revision_evidence,
    validate_current_run_revision,
)
from a_share_scanner.telegram_delivery import (  # noqa: E402
    DeliveryState,
    DeliveryUncertain,
    TelegramDelivery,
    TelegramDeliveryStore,
    chunk_message,
    canonical_receipt_envelope,
    derive_receipt_hmac_key,
    telegram_html_to_plaintext,
    receipt_hmac_key_id,
    sign_receipt_envelope,
    stable_delivery_key,
    verify_receipt_signature,
)
from a_share_scanner.historical_ledger import (  # noqa: E402
    HistoricalLedger,
    build_historical_ledger_payload,
    historical_rules_fingerprint,
    HistoricalLedgerError,
    LedgerBootstrapRequired,
    LedgerCollisionError,
    LedgerCoverageError,
    LedgerIntegrityError,
    coverage_digest_for_components,
    sign_late_delivery_proof,
    NO_SEND_PROVIDER_KEY_ID,
    NO_SEND_PROVIDER_CHAT_HASH,
    validate_historical_observation,
    validate_ledger_proposal,
)
from chan_recursive_engine.notify.telegram import TelegramClient, load_telegram_config  # noqa: E402
from chan_recursive_engine.a_share.universe import normalize_cn_symbol  # noqa: E402
from chan_recursive_engine.a_share.cache_health import inspect_cache_health  # noqa: E402
from a_share.run_daily_recommendation import (  # noqa: E402
    _candidate_bucket,
    _candidate_label,
    _read_config,
    _telegram_candidate_groups,
    bind_scoped_validation_scope,
    build_telegram_message,
)


DEFAULT_CONFIG = RUST_CORE_ROOT / "config" / "a_share_daily_scanner.json"
DEFAULT_UNIVERSE = VER5_RELEASE_ROOT / "config" / "a_share_full_universe.csv"
DEFAULT_RUST_BIN = RUST_CORE_ROOT / "target" / "release" / "seg_runner.exe"
DEFAULT_CALENDAR = RUST_CORE_ROOT / "config" / "a_share_trading_calendar_2026.json"
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "var" / "a_share" / "runtime"
DEFAULT_STATE_ROOT = REPO_ROOT / "var" / "a_share" / "state"
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "var" / "output" / "a_share_daily"
DEFAULT_CHILD = Path(__file__).resolve().with_name("run_daily_recommendation.py")
DEFAULT_TIMEOUT_SECONDS = 4 * 60 * 60
REQUIRED_REPORT_KEYS = ("json", "csv", "html", "summary", "results", "failures")
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_SESSION_CLOSE_TIME = datetime_time(15, 0)
_DEFAULT_DISABLED_CAUSAL_COVERAGE = {
    "causal_observer_capability": "disabled",
    "causal_observer_ready": False,
    "current_second_class_publishable": False,
    "causal_online_outbox_count": 0,
}


def _lock_v43_environment() -> None:
    """Pin every supervised stock run to the current production execution profile."""
    os.environ["CHAN_L0_RULESET"] = EXPECTED_RULESET
    os.environ["CHAN_L0_ENDPOINT_POLICY"] = EXPECTED_ENDPOINT_POLICY
    os.environ["CHAN_INCREMENTAL_SCOPE"] = EXPECTED_INCREMENTAL_SCOPE


def _capture_supervisor_run_revision(
    *,
    config_path: str | Path,
    run_dir: Path,
    preflight: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Persist the revision that the child and parent must both prove."""
    _lock_v43_environment()
    evidence = capture_run_revision(config_path=config_path)
    evidence_path = (run_dir / "run_revision.json").resolve()
    _atomic_json(evidence_path, evidence)
    record = {
        "path": str(evidence_path),
        "sha256": sha256_file(evidence_path),
        "run_revision_id": str(evidence.get("run_revision_id") or ""),
        "rule_version": str(evidence.get("rule_version") or ""),
        "ruleset": str(evidence.get("ruleset") or ""),
        "endpoint_policy": str(evidence.get("endpoint_policy") or ""),
        "incremental_scope": str(evidence.get("incremental_scope") or ""),
    }
    preflight["run_revision"] = dict(record)
    return evidence, record


def _validate_child_run_revision(
    child: Mapping[str, Any], expected: Mapping[str, Any]
) -> dict[str, Any]:
    """Require the child manifest to return the full captured revision proof."""
    actual = child.get("run_revision")
    if not isinstance(actual, Mapping):
        raise RunRevisionMismatch("child run revision evidence is missing")
    identity_fields = (
        "schema_version",
        "expected_rule_version",
        "rule_version",
        "ruleset",
        "endpoint_policy",
        "incremental_scope",
        "rule_source_revision",
        "algorithm_revision",
        "l0_signal_revision",
        "bsp_rules_revision",
        "config",
        "source_files",
        "run_revision_id",
    )
    changed = [field for field in identity_fields if actual.get(field) != expected.get(field)]
    if changed:
        raise RunRevisionMismatch(
            "child run revision evidence mismatch: " + ",".join(changed)
        )
    validation = actual.get("worker_validation")
    if not isinstance(validation, Mapping):
        raise RunRevisionMismatch("child worker revision validation is missing")
    try:
        checked = int(validation.get("checked_successful_workers") or 0)
        mismatch_count = int(validation.get("mismatch_count") or 0)
    except (TypeError, ValueError) as exc:
        raise RunRevisionMismatch("child worker revision validation is invalid") from exc
    expected_worker = {
        "rule_version": str(expected.get("rule_version") or ""),
        "algorithm_revision": str(expected.get("algorithm_revision") or ""),
        "l0_signal_revision": str(expected.get("l0_signal_revision") or ""),
        "run_revision_id": str(expected.get("run_revision_id") or ""),
    }
    worker_matches = all(
        str(validation.get(key) or "") == value
        for key, value in expected_worker.items()
    )
    if (
        validation.get("passed") is not True
        or checked <= 0
        or mismatch_count != 0
        or not worker_matches
    ):
        raise RunRevisionMismatch("child worker revision validation did not pass")
    return dict(validation)


def _validate_parent_run_revision(
    record: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    config_path: str | Path,
) -> dict[str, Any]:
    """Re-read the bound sidecar and reject evidence or live-source drift."""
    evidence_path = Path(str(record.get("path") or "")).resolve()
    if not evidence_path.is_file():
        raise RunRevisionMismatch("parent run revision evidence is missing")
    if str(record.get("sha256") or "") != sha256_file(evidence_path):
        raise RunRevisionMismatch("parent run revision evidence SHA mismatch")
    loaded = load_run_revision_evidence(evidence_path)
    if loaded != dict(expected):
        raise RunRevisionMismatch("parent run revision evidence body mismatch")
    if str(record.get("run_revision_id") or "") != str(
        expected.get("run_revision_id") or ""
    ):
        raise RunRevisionMismatch("parent run revision record identity mismatch")
    validate_current_run_revision(loaded, config_path=config_path)
    return loaded


def _nonempty_ledger_fields(value: Any, path_text: str = "") -> list[str]:
    """Find any non-empty causal/anchor ledger injection in config data."""
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, nested in value.items():
            key_text = str(key).lower()
            field_path = f"{path_text}.{key}" if path_text else str(key)
            if nested not in (None, "", [], {}) and key_text in {
                "ledger",
                "anchor_ledger",
                "first_class_anchor_ledger",
                "realtime_first_class_anchor_ledger",
            }:
                found.append(field_path)
            found.extend(_nonempty_ledger_fields(nested, field_path))
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            found.extend(_nonempty_ledger_fields(nested, f"{path_text}[{index}]"))
    return found


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="run-daily-supervised")
    parser.add_argument("--trade-date", default="")
    parser.add_argument("--calendar", type=Path, default=DEFAULT_CALENDAR)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument(
        "--production-local",
        type=Path,
        default=None,
        help="explicit production-local overlay; omitted runs with CLI/default paths",
    )
    parser.add_argument("--universe-csv", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--rust-bin", type=Path, default=DEFAULT_RUST_BIN)
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)
    parser.add_argument("--state-root", type=Path, default=DEFAULT_STATE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--cache-root", type=Path, default=VER5_RELEASE_ROOT / "data" / "a_share" / "kline_cache")
    parser.add_argument("--expected-stock-count", type=int, default=None)
    parser.add_argument(
        "--scoped-delivery-validation",
        action="store_true",
        help="explicit production delivery validation over a bounded stock slice",
    )
    parser.add_argument("--expected-cache-inventory", type=Path, default=None)
    parser.add_argument("--telegram-config", type=Path, default=VER5_RELEASE_ROOT / "config" / "telegram.local.json")
    parser.add_argument("--child-script", type=Path, default=DEFAULT_CHILD)
    parser.add_argument("--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--heartbeat-seconds", type=float, default=30.0)
    parser.add_argument("--no-send", action="store_true", help="do not deliver Telegram (tests/maintenance)")
    parser.add_argument(
        "--historical-ledger-bootstrap",
        action="store_true",
        help="explicit retrospective historical-ledger bootstrap; requires --no-send",
    )
    parser.add_argument("--test-mode", action="store_true", help="explicit small-pool test mode; forces no-send")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--no-refresh", action="store_true")
    return parser.parse_args(argv)


def _as_shanghai(value: datetime) -> datetime:
    """Normalize an injected/current timestamp to the exchange timezone."""
    if value.tzinfo is None:
        return value.replace(tzinfo=_SHANGHAI)
    return value.astimezone(_SHANGHAI)


def _resolve_trade_date(
    args: argparse.Namespace,
    *,
    now: datetime | None = None,
) -> str:
    """Resolve a production scan date without guessing or scanning intraday.

    An omitted ``--trade-date`` means "the most recent OPEN day whose regular
    session has closed" in the explicit whitelist.  This deliberately differs
    from ``date.today()``: a Task Scheduler invocation on Monday morning must
    rerun Friday, while a Monday evening invocation may scan Monday.  An
    explicit current-day request is rejected before 15:00 Shanghai time, even
    when that date would otherwise be accepted by the calendar.
    """
    current = _as_shanghai(now or now_shanghai())
    calendar = TradingCalendar(args.calendar)
    raw = str(getattr(args, "trade_date", "") or "").strip()
    if raw:
        try:
            target = date.fromisoformat(raw)
        except ValueError as exc:
            raise CalendarDataError(f"invalid trade date: {raw}") from exc
        if target == current.date() and current.time() < _SESSION_CLOSE_TIME:
            raise CalendarDataError(
                f"explicit current trade date {target.isoformat()} is not closed before 15:00 Asia/Shanghai"
            )
        if calendar.status(target) == "UNKNOWN":
            raise CalendarDataError(
                f"trade date is outside the explicit trading calendar: {target.isoformat()} (UNKNOWN)"
            )
        return target.isoformat()

    current_date = current.date()
    current_status = calendar.status(current_date)
    if current_status == "UNKNOWN":
        raise CalendarDataError(
            f"current Shanghai date is outside the explicit trading calendar: {current_date.isoformat()} (UNKNOWN)"
        )
    if current_status == "OPEN" and current.time() >= _SESSION_CLOSE_TIME:
        return current_date.isoformat()

    # Before the close on an OPEN day, or at any time on a calendar CLOSED
    # day (weekend/holiday), walk only through explicit whitelist entries.
    # UNKNOWN is never treated as a weekend: it is a data-integrity failure.
    candidate = current_date - timedelta(days=1)
    for _ in range(370):
        status = calendar.status(candidate)
        if status == "OPEN":
            return candidate.isoformat()
        if status == "UNKNOWN":
            raise CalendarDataError(
                f"cannot resolve the most recent closed OPEN day: {candidate.isoformat()} is UNKNOWN"
            )
        candidate -= timedelta(days=1)
    raise CalendarDataError(
        f"cannot resolve the most recent closed OPEN day before {current_date.isoformat()}"
    )


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(dict(payload), ensure_ascii=False, indent=2))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _pending_success_pointer_path(runtime_root: Path, run_id: str) -> Path:
    """Return a per-run pointer that can never overwrite the canonical one."""
    return runtime_root / f"latest_success.{run_id}.pending.json"


_SCOPED_VALIDATION_SCOPE_KEYS = (
    "mode",
    "offset",
    "limit",
    "scan_expected_stock_count",
    "production_expected_stock_count",
    "symbols_sha256",
)


def _validate_scoped_child_validation_scope(
    child: Mapping[str, Any],
    args: argparse.Namespace,
) -> None:
    expected = getattr(args, "validation_scope", None)
    actual = child.get("validation_scope")
    if not isinstance(expected, Mapping) or not isinstance(actual, Mapping):
        raise ArtifactValidationError(
            "scoped validation_scope is missing from supervisor args or child manifest"
        )
    for key in _SCOPED_VALIDATION_SCOPE_KEYS:
        if key not in expected or key not in actual:
            raise ArtifactValidationError(
                f"scoped validation_scope field is missing: {key}"
            )
        if actual[key] != expected[key]:
            raise ArtifactValidationError(
                f"scoped validation_scope mismatch: {key}"
            )


def _run_order_key(manifest: Mapping[str, Any], pointer: Mapping[str, Any] | None = None) -> tuple[float, float, float, str]:
    """Return a comparable SUCCEEDED-run order without trusting generated_at.

    ``finished_at`` is the durable wall-clock order.  A producer may also
    persist a monotonic run marker (the names below cover v1/v2 fixtures); it
    breaks ties when two manifests finish in the same second.  The run id is
    only a deterministic final tie-breaker and is never used to make an old
    run newer than a later timestamp.
    """
    def _timestamp(value: Any) -> float:
        try:
            parsed = datetime.fromisoformat(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=_SHANGHAI)
            return parsed.timestamp()
        except (TypeError, ValueError, OverflowError):
            return 0.0

    def _number(*names: str) -> float:
        source: Mapping[str, Any] = manifest
        for name in names:
            value = source.get(name)
            if value not in (None, ""):
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
        if pointer is not None:
            for name in names:
                value = pointer.get(name)
                if value not in (None, ""):
                    try:
                        return float(value)
                    except (TypeError, ValueError):
                        continue
        return 0.0

    return (
        _timestamp(manifest.get("finished_at") or manifest.get("updated_at")),
        _number("monotonic_finished_at", "finished_monotonic", "finished_monotonic_ns", "monotonic_run_order", "run_order", "monotonic_ns"),
        _timestamp(manifest.get("started_at")),
        str(manifest.get("run_id") or (pointer or {}).get("run_id") or ""),
    )


def _load_succeeded_pointer_manifest(pointer: Mapping[str, Any]) -> dict[str, Any] | None:
    # The pointer may still advertise COMPLETING if the process crashed
    # after the terminal manifest became durable.  Recovery trusts the
    # manifest status and can complete this final pointer flip safely.
    if str(pointer.get("manifest_status") or "").upper() not in {"COMPLETING", "SUCCEEDED"}:
        return None
    manifest_path = Path(str(pointer.get("manifest") or ""))
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, Mapping) or str(manifest.get("status") or "").upper() != "SUCCEEDED":
        return None
    if str(manifest.get("run_id") or "") != str(pointer.get("run_id") or ""):
        return None
    if str(manifest.get("trade_date") or "") != str(pointer.get("trade_date") or ""):
        return None
    return dict(manifest)


def _promote_pending_success_pointer(
    pending_path: Path,
    *,
    canonical_path: Path | None = None,
) -> dict[str, Any]:
    """Promote one pending pointer only after its manifest is SUCCEEDED."""
    pending = json.loads(pending_path.read_text(encoding="utf-8"))
    if not isinstance(pending, Mapping):
        raise RuntimeError("pending success pointer must be an object")
    if str(pending.get("manifest_status") or "").upper() not in {"COMPLETING", "SUCCEEDED"}:
        raise RuntimeError("pending success pointer is not recoverable")
    manifest = _load_succeeded_pointer_manifest(pending)
    if manifest is None:
        raise RuntimeError("pending pointer manifest is not SUCCEEDED or identity mismatches")
    canonical = canonical_path or pending_path.parent / "latest_success.json"
    if canonical.is_file():
        try:
            existing_pointer = json.loads(canonical.read_text(encoding="utf-8"))
            existing_manifest = (
                _load_succeeded_pointer_manifest(existing_pointer)
                if isinstance(existing_pointer, Mapping)
                else None
            )
            if existing_manifest is not None and _run_order_key(manifest, pending) <= _run_order_key(existing_manifest, existing_pointer):
                # Recovery is strictly monotonic: an old pending pointer can
                # never walk the canonical success backwards.
                return dict(existing_pointer)
        except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
            pass
    promoted = dict(pending)
    promoted["manifest_status"] = "SUCCEEDED"
    promoted["publish_phase"] = "PROMOTED"
    promoted["updated_at"] = iso_now()
    _atomic_json(canonical, promoted)
    readback = json.loads(canonical.read_text(encoding="utf-8"))
    if (
        not isinstance(readback, Mapping)
        or str(readback.get("manifest_status") or "").upper() != "SUCCEEDED"
        or str(readback.get("run_id") or "") != str(manifest.get("run_id") or "")
        or str(readback.get("trade_date") or "") != str(manifest.get("trade_date") or "")
    ):
        raise RuntimeError("canonical success pointer read-back mismatch")
    return dict(readback)


def _promote_succeeded_pending(runtime_root: Path) -> list[dict[str, Any]]:
    """Crash recovery: promote only pending pointers backed by SUCCEEDED manifests."""
    candidates: list[tuple[tuple[float, float, float, str], Path]] = []
    for path in sorted(runtime_root.glob("latest_success.*.pending.json")):
        try:
            pending = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(pending, Mapping):
                manifest = _load_succeeded_pointer_manifest(pending)
                if manifest is not None:
                    candidates.append((_run_order_key(manifest, pending), path))
        except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
            continue
    if not candidates:
        return []
    promoted: list[dict[str, Any]] = []
    # Never walk an older pending pointer over a newer canonical success.
    _, newest = max(candidates, key=lambda item: item[0])
    try:
        promoted.append(_promote_pending_success_pointer(newest, canonical_path=runtime_root / "latest_success.json"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError, RuntimeError):
        pass
    return promoted



_DELIVERY_NOT_SENT_REASONS = {"no_send", "disabled_by_production_config"}
_DELIVERY_KIND = "a_share_daily_report"
_DELIVERY_OUTCOME_SCHEMA = "a_share_telegram_delivery_outcome_v1"
_DELIVERY_IDENTITY_FIELDS = (
    "trade_date",
    "run_id",
    "kind",
    "report_sha256",
    "message_sha256",
    "chat_hash",
    "canonical_reports_digest",
    "chunk_count",
)


def _read_json_mapping(path: Path) -> dict[str, Any] | None:
    """Read one JSON object without treating malformed state as valid evidence."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return dict(value) if isinstance(value, Mapping) else None


def _delivery_sidecar(run_dir: Path) -> dict[str, Any] | None:
    return _read_json_mapping(run_dir / "telegram_delivery_outcome.json")


def _delivery_metadata(
    payload: Mapping[str, Any],
    *,
    run_dir: Path,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[str]]:
    """Merge manifest and outcome-sidecar metadata, rejecting identity conflicts."""
    manifest_delivery = payload.get("delivery")
    manifest_delivery = dict(manifest_delivery) if isinstance(manifest_delivery, Mapping) else None
    sidecar = _delivery_sidecar(run_dir)
    sidecar_malformed = (run_dir / "telegram_delivery_outcome.json").is_file() and sidecar is None
    sidecar_delivery = sidecar.get("delivery") if isinstance(sidecar, Mapping) else None
    sidecar_delivery = dict(sidecar_delivery) if isinstance(sidecar_delivery, Mapping) else None
    if manifest_delivery is None and sidecar_delivery is None:
        return None, sidecar, ["sidecar_malformed"] if sidecar_malformed else []
    merged = dict(manifest_delivery or {})
    conflicts: list[str] = []
    for key, value in (sidecar_delivery or {}).items():
        if key in merged and merged[key] not in (None, "") and value not in (None, ""):
            if key in _DELIVERY_IDENTITY_FIELDS and str(merged[key]) != str(value):
                conflicts.append(key)
        if key not in merged or merged[key] in (None, ""):
            merged[key] = value
    if sidecar_malformed:
        conflicts.append("sidecar_malformed")
    return merged, sidecar, conflicts


def _strict_int(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    if str(value).strip() != str(parsed):
        # Do not accept "1.0", floats, or other lossy legacy coercions.
        return None
    return parsed


def _receipt_hmac_for_args(args: argparse.Namespace) -> tuple[bytes | None, str]:
    """Resolve the current in-memory Telegram receipt trust root.

    The trust root is always derived from the current bot token, never from a
    caller-supplied raw HMAC key.  Production resolves the token from the
    configured Telegram credential file or environment; ``telegram_bot_token``
    remains a narrow in-memory test/runtime injection and is still constrained
    by the immutable ledger key id during recovery.
    """

    token: Any = None
    config_path = getattr(args, "telegram_config", None)
    if config_path not in (None, ""):
        try:
            credentials = load_telegram_config(config_path)
        except Exception:
            credentials = None
        if isinstance(credentials, Mapping):
            token = credentials.get("bot_token")
    if not isinstance(token, str) or not token.strip():
        token = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TG_BOT_TOKEN")
    if not isinstance(token, str) or not token.strip():
        token = getattr(args, "telegram_bot_token", None)
    if not isinstance(token, str) or not token.strip():
        return None, ""
    try:
        key = derive_receipt_hmac_key(token)
    except (TypeError, ValueError):
        return None, ""
    return key, receipt_hmac_key_id(key)


def _strict_receipt_verification(
    *,
    args: argparse.Namespace,
    payload: Mapping[str, Any],
    delivery: Mapping[str, Any] | None,
    sidecar: Mapping[str, Any] | None,
    delivery_store: TelegramDeliveryStore | None,
    scope_records: Sequence[Mapping[str, Any]] | None = None,
    scope_error: str = "",
    receipt_hmac_key: bytes | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Verify one complete SENT receipt set with no wildcard fields."""
    if not isinstance(delivery, Mapping):
        return False, "delivery metadata is missing or malformed", {}
    run_id = str(payload.get("run_id") or delivery.get("run_id") or "").strip()
    trade_date = str(payload.get("trade_date") or delivery.get("trade_date") or "").strip()
    if not run_id or not trade_date:
        return False, "run identity is missing", {}
    expected_run_id = str(delivery.get("run_id") or run_id).strip()
    if expected_run_id != run_id:
        return False, "delivery run_id does not match manifest", {}
    expected_trade_date = str(delivery.get("trade_date") or trade_date).strip()
    if expected_trade_date != trade_date:
        return False, "delivery trade_date does not match manifest", {}
    kind = str(delivery.get("kind") or "").strip()
    digest = str(delivery.get("canonical_reports_digest") or "").strip()
    report_sha = str(delivery.get("report_sha256") or "").strip()
    message_sha = str(delivery.get("message_sha256") or payload.get("message_sha256") or "").strip()
    manifest_sha = str(payload.get("message_sha256") or "").strip()
    chat_hash = str(delivery.get("chat_hash") or "").strip()
    if not kind or kind != _DELIVERY_KIND:
        return False, "delivery kind is missing or invalid", {}
    if not digest:
        return False, "canonical_reports_digest must be non-empty", {}
    if not manifest_sha:
        return False, "manifest message SHA is missing", {}
    if not report_sha or not message_sha or report_sha != message_sha:
        return False, "message/report SHA is missing or inconsistent", {}
    if manifest_sha and manifest_sha != message_sha:
        return False, "manifest message SHA conflicts with delivery", {}
    if not chat_hash:
        return False, "chat identity is missing", {}
    if receipt_hmac_key is None:
        return False, "Telegram receipt trust root is unavailable", {}
    try:
        expected_key_id = receipt_hmac_key_id(receipt_hmac_key)
    except Exception:
        return False, "Telegram receipt trust root is unavailable", {}
    declared_provider_key_id = str(delivery.get("provider_key_id") or "").strip()
    if delivery.get("enabled") is True and not declared_provider_key_id:
        return False, "send-enabled delivery provider key id is missing", {}
    if declared_provider_key_id and declared_provider_key_id != expected_key_id:
        return False, "delivery provider key id does not match current token", {}
    declared_provider_chat_hash = str(delivery.get("provider_chat_hash") or "").strip()
    if delivery.get("enabled") is True and not declared_provider_chat_hash:
        return False, "send-enabled delivery provider chat identity is missing", {}
    if declared_provider_chat_hash and declared_provider_chat_hash != chat_hash:
        return False, "delivery provider chat identity does not match target", {}
    chunk_count = _strict_int(delivery.get("chunk_count"))
    if chunk_count is None or chunk_count <= 0:
        return False, "chunk_count must be a positive integer", {}
    raw_keys = delivery.get("receipt_keys")
    if not isinstance(raw_keys, list) or len(raw_keys) != chunk_count:
        return False, "receipt_keys count does not equal chunk_count", {}
    receipt_keys = [str(item).strip() for item in raw_keys]
    if any(not item for item in receipt_keys) or len(set(receipt_keys)) != chunk_count:
        return False, "receipt_keys must be unique and non-empty", {}
    indices: list[int] = []
    expected_chunks = delivery.get("receipt_chunks")
    chunk_refs: dict[str, Mapping[str, Any]] = {}
    if scope_error:
        return False, scope_error, {}
    if not isinstance(expected_chunks, list) or len(expected_chunks) != chunk_count:
        return False, "receipt_chunks must be a list matching positive chunk_count", {}
    for expected_index, item in enumerate(expected_chunks):
        if not isinstance(item, Mapping):
            return False, "receipt_chunks contains malformed entry", {}
        key = str(item.get("delivery_key") or "").strip()
        if not key or key in chunk_refs:
            return False, "receipt_chunks references are not unique", {}
        # The receipt list is an ordered commitment, not a set.  Accepting a
        # valid contiguous set in a different order lets a caller detach the
        # provider acknowledgement from the message chunk it authorizes.
        ref_index = _strict_int(item.get("chunk_index"))
        if ref_index != expected_index:
            return False, "receipt_chunks are not ordered by chunk_index", {"expected": expected_index, "actual": ref_index}
        chunk_refs[key] = item
    if set(chunk_refs) != set(receipt_keys):
        return False, "receipt_chunks references do not match receipt_keys", {}
    declared_acks = delivery.get("provider_receipts")
    if declared_acks is None:
        declared_acks = delivery.get("provider_ack")
    if declared_acks is None:
        declared_acks = delivery.get("receipt_acks")
    declared_ack_by_key: dict[str, Mapping[str, Any]] = {}
    if declared_acks is not None:
        if not isinstance(declared_acks, list) or len(declared_acks) != chunk_count:
            return False, "receipt acknowledgements must match chunk_count", {}
        for expected_index, item in enumerate(declared_acks):
            if not isinstance(item, Mapping):
                return False, "receipt acknowledgement is malformed", {}
            item_key = str(item.get("delivery_key") or "").strip()
            if not item_key or item_key in declared_ack_by_key:
                return False, "receipt acknowledgement keys are not unique", {}
            ack_index = _strict_int(item.get("chunk_index"))
            if ack_index != expected_index:
                return False, "receipt acknowledgements are not ordered by chunk_index", {"expected": expected_index, "actual": ack_index}
            declared_ack_by_key[item_key] = item
        if set(declared_ack_by_key) != set(receipt_keys):
            return False, "receipt acknowledgement keys do not match receipt_keys", {}
    if scope_records is not None:
        if len(scope_records) != chunk_count:
            return False, "scoped receipt count does not equal chunk_count", {}
        scope_by_key: dict[str, Mapping[str, Any]] = {}
        for item in scope_records:
            key = str(item.get("delivery_key") or "").strip()
            if not key or key in scope_by_key:
                return False, "scoped receipt keys are not unique", {}
            scope_by_key[key] = item
        if set(scope_by_key) != set(receipt_keys):
            return False, "scoped receipt set does not match receipt_keys", {}
        records = [dict(scope_by_key[key]) for key in receipt_keys]
    elif delivery_store is not None:
        try:
            records: list[dict[str, Any]] = []
            for key in receipt_keys:
                record = delivery_store.get(key)
                if not isinstance(record, Mapping):
                    return False, "receipt reference is missing", {"missing_key": key}
                records.append(dict(record))
        except DeliveryUncertain as exc:
            return False, f"telegram receipt store is unreadable: {exc}", {}
    else:
        return False, "telegram delivery store is unavailable", {}
    if len(records) != chunk_count:
        return False, "receipt count does not equal chunk_count", {}
    adopted_keys = {
        str(item).strip()
        for item in (delivery.get("adopted_receipt_keys") or [])
        if str(item).strip()
    } if isinstance(delivery.get("adopted_receipt_keys"), list) else set()

    provider_receipts: list[dict[str, Any]] = []
    # Normalize store records by immutable delivery_key, while retaining the
    # ordered receipt_keys commitment checked below.
    records_by_key: dict[str, Mapping[str, Any]] = {}
    for item in records:
        item_key = str(item.get("delivery_key") or "").strip()
        if not item_key or item_key in records_by_key:
            return False, "scoped receipt keys are not unique", {}
        records_by_key[item_key] = item
    if set(records_by_key) != set(receipt_keys):
        return False, "receipt store set does not match receipt_keys", {}
    for expected_index, key in enumerate(receipt_keys):
        record = records_by_key[key]
        if str(record.get("delivery_key") or "").strip() != key:
            return False, "receipt delivery_key mismatch", {"delivery_key": key}
        if str(record.get("trade_date") or "").strip() != trade_date:
            return False, "receipt trade_date mismatch", {"delivery_key": key}
        if str(record.get("kind") or "").strip() != kind:
            return False, "receipt kind mismatch", {"delivery_key": key}
        if str(record.get("canonical_reports_digest") or "").strip() != digest:
            return False, "receipt canonical digest mismatch", {"delivery_key": key}
        if str(record.get("report_sha256") or "").strip() != report_sha:
            return False, "receipt report SHA mismatch", {"delivery_key": key}
        if str(record.get("chat_hash") or "").strip() != chat_hash:
            return False, "receipt chat identity mismatch", {"delivery_key": key}
        if str(record.get("state") or "").upper() != DeliveryState.SENT.value:
            return False, "receipt state is not SENT", {"delivery_key": key}
        index = _strict_int(record.get("chunk_index"))
        if index is None:
            return False, "receipt chunk index is invalid", {"delivery_key": key}
        if index != expected_index:
            return False, "receipt_keys are not ordered by chunk_index", {"expected": expected_index, "actual": index, "delivery_key": key}
        record_chunk_sha = str(record.get("chunk_sha256") or "").strip()
        if not record_chunk_sha:
            return False, "receipt chunk SHA is missing", {"delivery_key": key}
        expected_plaintext_sha = str(record.get("expected_plaintext_sha256") or "").strip()
        if not expected_plaintext_sha:
            return False, "receipt expected plaintext hash is missing", {"delivery_key": key}
        provider_signature = str(record.get("provider_signature") or "").strip()
        provider_key_id = str(record.get("provider_key_id") or "").strip()
        if not provider_signature or not provider_key_id:
            return False, "receipt provider signature/key id is missing", {"delivery_key": key}
        if provider_key_id != expected_key_id:
            return False, "receipt provider key id does not match current token", {"delivery_key": key}
        provider_message_id = record.get("provider_message_id")
        if isinstance(provider_message_id, bool) or not isinstance(provider_message_id, int) or provider_message_id <= 0:
            return False, "receipt provider message_id is not a positive integer", {"delivery_key": key}
        provider_chat_hash = str(record.get("provider_chat_hash") or "").strip()
        if not provider_chat_hash or provider_chat_hash != chat_hash:
            return False, "receipt provider chat identity is missing or mismatched", {"delivery_key": key}
        provider_text_sha256 = str(record.get("provider_text_sha256") or "").strip()
        if not provider_text_sha256 or provider_text_sha256 != expected_plaintext_sha:
            return False, "receipt provider text hash is missing or mismatched", {"delivery_key": key}
        envelope = canonical_receipt_envelope(
            trade_date=trade_date,
            run_id=str(record.get("run_id") or ""),
            delivery_key=key,
            chunk_index=index,
            chunk_sha256=record_chunk_sha,
            expected_plaintext_sha256=expected_plaintext_sha,
            report_sha256=report_sha,
            chat_hash=chat_hash,
            kind=kind,
            canonical_reports_digest=digest,
            message_id=provider_message_id,
            provider_chat_hash=provider_chat_hash,
            provider_text_sha256=provider_text_sha256,
        )
        if not verify_receipt_signature(envelope, provider_signature, receipt_hmac_key):
            return False, "receipt provider signature mismatch", {"delivery_key": key}
        expected_key = stable_delivery_key(
            trade_date=trade_date,
            run_id=run_id,
            chunk_index=index,
            chunk_text="",
            report_sha256=report_sha,
            chat_hash=chat_hash,
            kind=kind,
            canonical_reports_digest=digest,
        )
        if key != expected_key:
            return False, "receipt delivery_key is not bound to report identity", {"delivery_key": key}
        reference = chunk_refs[key]
        ref_index = _strict_int(reference.get("chunk_index"))
        ref_sha = str(reference.get("chunk_sha256") or "").strip()
        ref_expected_plaintext = str(reference.get("expected_plaintext_sha256") or "").strip()
        if ref_index is None or ref_index != index or not ref_sha or not ref_expected_plaintext:
            return False, "receipt chunk reference is inconsistent", {"delivery_key": key}
        if ref_sha != record_chunk_sha or ref_expected_plaintext != expected_plaintext_sha:
            return False, "receipt chunk SHA mismatch", {"delivery_key": key}
        record_run = str(record.get("run_id") or "").strip()
        if record_run != run_id:
            # Cross-run reuse is valid only when the SENT receipt carries a
            # persisted adoption marker, or the current outcome sidecar
            # explicitly references the adopted key.
            if (
                str(record.get("state") or "").upper() != DeliveryState.SENT.value
                or (
                    str(record.get("adopted_from_run_id") or "").strip() == ""
                    and key not in adopted_keys
                )
                or (
                    str(record.get("adoption_reference") or "").strip()
                    not in {"", key}
                    and key not in adopted_keys
                )
            ):
                return False, "receipt run_id is not adopted by current run", {"delivery_key": key}
        provider_receipts.append(
            {
                "provider": "telegram",
                "message_id": provider_message_id,
                "provider_chat_hash": provider_chat_hash,
                "provider_text_sha256": provider_text_sha256,
                "expected_plaintext_sha256": expected_plaintext_sha,
                "provider_signature": provider_signature,
                "provider_key_id": provider_key_id,
                "trade_date": trade_date,
                "run_id": record_run,
                "delivery_key": key,
                "chunk_index": index,
                "chunk_sha256": record_chunk_sha,
                "report_sha256": report_sha,
                "chat_hash": chat_hash,
                "kind": kind,
                "canonical_reports_digest": digest,
            }
        )
        if declared_ack_by_key:
            declared_ack = declared_ack_by_key[key]
            for field in (
                "provider", "message_id", "provider_chat_hash", "provider_text_sha256",
                "expected_plaintext_sha256",
                "provider_signature", "provider_key_id", "delivery_key", "chunk_index",
                "chunk_sha256", "report_sha256", "chat_hash", "kind", "canonical_reports_digest",
            ):
                actual_declared = declared_ack.get(field)
                if actual_declared is None or str(actual_declared) != str(provider_receipts[-1][field]):
                    return False, f"receipt acknowledgement binding mismatch: {field}", {"delivery_key": key}
        indices.append(index)
    if sorted(indices) != list(range(chunk_count)):
        return False, "receipt chunk indices are not contiguous", {"indices": sorted(indices)}
    return True, "strict SENT receipts verified", {
        "receipt_count": chunk_count,
        "receipt_keys": receipt_keys,
        "receipt_states": [DeliveryState.SENT.value] * chunk_count,
        "canonical_reports_digest": digest,
        "report_sha256": report_sha,
        "message_sha256": message_sha,
        "chat_hash": chat_hash,
        "provider_receipts": provider_receipts,
        # Compatibility alias for older sidecars; entries are still signed
        # envelopes, never an authorization-only ordinary mapping.
        "provider_ack": provider_receipts,
    }


def _deterministic_not_sent(args: argparse.Namespace, delivery: Mapping[str, Any] | None) -> bool:
    """Return true only for explicit, runtime-consistent no-send evidence."""
    if not isinstance(delivery, Mapping) or delivery.get("enabled") is not False:
        return False
    reason = delivery.get("reason")
    if reason not in _DELIVERY_NOT_SENT_REASONS:
        return False
    no_send = bool(getattr(args, "no_send", False))
    telegram_enabled = bool(getattr(args, "telegram_enabled", True))
    if reason == "no_send":
        return no_send
    return (not no_send) and telegram_enabled is False


def _scan_delivery_scope(
    delivery_store: TelegramDeliveryStore | None,
    *,
    run_id: str,
    trade_date: str,
    kind: str = _DELIVERY_KIND,
) -> tuple[list[dict[str, Any]], str]:
    """Read all durable records for one run/date/kind scope.

    Recovery must not trust a manifest's receipt_keys to decide that a run had
    no side effect.  A malformed/unreadable store is itself an uncertain
    outcome and is returned as an error string.
    """
    if delivery_store is None:
        return [], "telegram delivery store is unavailable"
    try:
        records = delivery_store.all()
    except DeliveryUncertain as exc:
        return [], f"telegram receipt store is unreadable: {exc}"
    scoped: list[dict[str, Any]] = []
    errors: list[str] = []
    for record in records:
        record_run = str(record.get("run_id") or "").strip()
        record_date = str(record.get("trade_date") or "").strip()
        record_kind = str(record.get("kind") or "").strip()
        if record_run != str(run_id):
            continue
        # Once a run id is known, its ledger trade_date/kind are immutable
        # scope authorities.  A same-run record with a missing or conflicting
        # field is evidence of corruption, never an unrelated record to skip.
        if record_date != str(trade_date):
            errors.append("same-run delivery record trade_date conflicts with ledger identity")
        if record_kind != str(kind):
            errors.append("same-run delivery record kind is missing or conflicts with ledger identity")
        scoped.append(dict(record))
    return scoped, "; ".join(sorted(set(errors)))


def _historical_stage(payload: Mapping[str, Any], *, run_dir: Path) -> dict[str, Any] | None:
    stage = payload.get("historical_ledger")
    stage = dict(stage) if isinstance(stage, Mapping) else None
    if stage is None:
        sidecar = _read_json_mapping(run_dir / "historical_ledger_stage.json")
        if isinstance(sidecar, Mapping):
            stage = dict(sidecar)
    return stage


def _verify_recovery_reports(
    args: argparse.Namespace,
    payload: Mapping[str, Any],
    *,
    run_dir: Path,
    trade_date: str,
    run_id: str,
) -> tuple[bool, str]:
    """Verify the immutable report evidence before completing a crash window.

    A SENT receipt proves a provider side effect, not that the message was
    built from the canonical reports for this run.  Recovery therefore needs
    the same child/report evidence as the normal supervisor path.  Older
    manifests may only retain the supervisor's validated ``artifacts`` map;
    that map is accepted as a narrow compatibility form after all six files,
    names, trade-date binding, and SHA-256 values are rechecked.
    """
    child_claim = str(payload.get("child_manifest") or "").strip()
    if child_claim:
        child_path = Path(child_claim).resolve()
        expected_child = (run_dir / "child_manifest.json").resolve()
        if child_path != expected_child:
            return False, "child manifest path is not bound to the run directory"
        child = _read_json_mapping(child_path)
        if not isinstance(child, Mapping):
            return False, "child manifest is missing or malformed"
        if str(child.get("run_id") or "") != str(run_id) or str(child.get("trade_date") or "") != str(trade_date):
            return False, "child manifest identity mismatch"
        if Path(str(child.get("runtime_dir") or "")).resolve() != run_dir.resolve():
            return False, "child runtime directory mismatch"
        files = child.get("files")
        if not isinstance(files, Mapping):
            return False, "child report file map is missing"
        report_paths: list[Path] = []
        for key in REQUIRED_REPORT_KEYS:
            raw = files.get(key)
            raw_path = raw.get("path") if isinstance(raw, Mapping) else raw
            if not raw_path:
                return False, f"child report is missing: {key}"
            report_paths.append(Path(str(raw_path)).resolve())
        parents = {path.parent for path in report_paths}
        if len(parents) != 1:
            return False, "child reports do not share one output directory"
        try:
            _validate_reports(
                child,
                run_dir=run_dir,
                trade_date=trade_date,
                run_id=run_id,
                output_dir=next(iter(parents)),
            )
        except (ArtifactValidationError, OSError, UnicodeError, TypeError, ValueError) as exc:
            return False, f"canonical report evidence failed: {type(exc).__name__}"
        return True, "canonical report evidence verified"

    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, Mapping) or any(key not in artifacts for key in REQUIRED_REPORT_KEYS):
        return False, "canonical report artifacts are missing"
    paths: dict[str, Path] = {}
    expected_hashes: dict[str, str] = {}
    fixed_names = {
        "json": "daily_candidates.json",
        "csv": "daily_candidates.csv",
        "html": "daily_candidates.html",
        "summary": "scan_summary.json",
        "results": "scan_results.json",
        "failures": "scan_failures.csv",
    }
    for key in REQUIRED_REPORT_KEYS:
        raw = artifacts.get(key)
        raw_path = raw.get("path") if isinstance(raw, Mapping) else raw
        if not raw_path:
            return False, f"canonical report artifact is missing: {key}"
        path = Path(str(raw_path)).resolve()
        if path.name != fixed_names[key] or str(trade_date) not in path.parts:
            return False, f"canonical report artifact identity mismatch: {key}"
        paths[key] = path
        if isinstance(raw, Mapping) and raw.get("sha256"):
            expected_hashes[key] = str(raw["sha256"])
    if len({str(path) for path in paths.values()}) != len(REQUIRED_REPORT_KEYS):
        return False, "canonical report artifacts are not distinct"
    try:
        validate_artifacts(paths, expected_sha256=expected_hashes)
    except (ArtifactValidationError, OSError, UnicodeError, TypeError, ValueError) as exc:
        return False, f"canonical report evidence failed: {type(exc).__name__}"
    return True, "canonical report artifact evidence verified"


def _complete_crash_after_sent_manifest(
    args: argparse.Namespace,
    payload: Mapping[str, Any],
    *,
    manifest_path: Path,
    run_dir: Path,
    run_id: str,
    trade_date: str,
    delivery: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    """Atomically finish a COMPLETING manifest only after all evidence passes."""
    if str(payload.get("status") or "").upper() != "COMPLETING":
        return None, "manifest is not COMPLETING"
    pending_path = _pending_success_pointer_path(args.runtime_root, run_id)
    pending = _read_json_mapping(pending_path)
    if not isinstance(pending, Mapping):
        return None, "pending success pointer is missing or malformed"
    if str(pending.get("run_id") or "") != str(run_id) or str(pending.get("trade_date") or "") != str(trade_date):
        return None, "pending success pointer identity mismatch"
    if str(Path(str(pending.get("manifest") or "")).resolve()) != str(manifest_path.resolve()):
        return None, "pending success pointer manifest mismatch"
    if str(pending.get("manifest_status") or "").upper() not in {"COMPLETING", "SUCCEEDED"}:
        return None, "pending success pointer is not recoverable"
    if str(pending.get("publish_phase") or "").upper() not in {"PENDING_PREPARED", "READY_TO_PROMOTE"}:
        return None, "pending success pointer publish phase is not recoverable"
    reports_ok, reports_reason = _verify_recovery_reports(
        args,
        payload,
        run_dir=run_dir,
        trade_date=trade_date,
        run_id=run_id,
    )
    if not reports_ok:
        return None, reports_reason
    fields: dict[str, Any] = {
        "delivery": dict(delivery),
        "pointer": str(args.runtime_root / "latest_success.json"),
        "pending_pointer": str(pending_path),
        "recovery": "crash_after_sent_evidence_verified",
    }
    for key in (
        "child_exit_code",
        "child_manifest",
        "artifacts",
        "causal_gate",
        "historical_ledger",
        "message_sha256",
    ):
        if key in payload:
            fields[key] = payload[key]
    try:
        completed = RunManifestStore(manifest_path, run_id=run_id).finalize(
            ok=True,
            status="SUCCEEDED",
            **fields,
        )
    except Exception as exc:
        return None, f"manifest completion failed: {type(exc).__name__}"
    return dict(completed), "crash-after-SENT manifest completed"


def _recover_historical_ledger_delivery(
    args: argparse.Namespace,
    *,
    allowed_statuses: set[str],
) -> list[dict[str, Any]]:
    """Recover every ledger outcome through one strict delivery classifier."""
    if not getattr(args, "historical_ledger_enabled", False):
        return []
    configured_path = Path(
        getattr(args, "historical_ledger_path", args.state_root / "historical_ledger.sqlite")
    ).resolve()
    ledger = HistoricalLedger(configured_path)
    try:
        delivery_store = TelegramDeliveryStore(
            getattr(args, "telegram_state_path", args.state_root / "telegram_delivery.json")
        )
    except Exception:
        delivery_store = None
    receipt_hmac_key, receipt_key_id = _receipt_hmac_for_args(args)
    recovered: list[dict[str, Any]] = []
    for manifest_path in sorted(Path(args.runtime_root).rglob("manifest.json")):
        payload = _read_json_mapping(manifest_path)
        if not isinstance(payload, Mapping):
            continue
        status = str(payload.get("status") or "").upper()
        if status not in allowed_statuses:
            continue
        run_dir = manifest_path.parent
        stage = _historical_stage(payload, run_dir=run_dir)
        if not isinstance(stage, Mapping):
            orphan_run_id = str(payload.get("run_id") or "").strip()
            orphan_row = ledger.run(orphan_run_id) if orphan_run_id else None
            if (
                orphan_row is not None
                and str(orphan_row.get("terminal_status") or "").upper() == "PROPOSED"
            ):
                uncertain = ledger.mark_delivery_uncertain(
                    orphan_run_id,
                    reason="historical ledger stage sidecar is missing or malformed",
                )
                recovered.append(uncertain)
                _atomic_json(
                    run_dir / "historical_ledger_recovery.json",
                    {
                        "schema_version": "a_share_historical_delivery_recovery_v2",
                        "run_id": orphan_run_id,
                        "manifest_status": status,
                        "state": "DELIVERY_UNCERTAIN",
                        "delivery_state": "DELIVERY_UNCERTAIN",
                        "reason": "historical ledger stage sidecar is missing or malformed",
                        "transition": uncertain,
                    },
                )
            continue
        stage_state = str(stage.get("state") or "").upper()
        manifest_run_id = str(payload.get("run_id") or "").strip()
        stage_run_id = str(stage.get("run_id") or "").strip()
        if manifest_run_id and stage_run_id and manifest_run_id != stage_run_id:
            # The two untrusted claims identify different ledger rows.  Do not
            # guess which row to mutate; neither can authorize recovery.
            continue
        run_id = stage_run_id or manifest_run_id
        if not run_id:
            continue
        existing_run = ledger.run(run_id)
        if existing_run is None:
            continue
        ledger_status = str(existing_run.get("terminal_status") or "").upper()
        # The SQLite ledger row is the immutable identity authority.  Manifest
        # and stage values are merely claims and every present field must match
        # exactly; mismatches become an uncertainty scope error rather than a
        # reason to abandon or reinterpret the run.
        authoritative_trade_date = str(existing_run.get("trade_date") or "").strip()
        authoritative_kind = str(existing_run.get("delivery_kind") or "a_share_daily_report").strip()
        authoritative_provider_key_id = str(existing_run.get("provider_key_id") or "").strip()
        authoritative_provider_chat_hash = str(existing_run.get("provider_chat_hash") or "").strip()
        authoritative_path = str(existing_run.get("ledger_path") or "").strip()
        identity_errors: list[str] = []
        if (
            not authoritative_trade_date
            or not authoritative_kind
            or not authoritative_provider_key_id
            or not authoritative_provider_chat_hash
            or Path(authoritative_path).resolve() != configured_path
        ):
            identity_errors.append("ledger run immutable identity is missing or conflicts with configured path")
        for label, actual, expected in (
            ("manifest run_id", payload.get("run_id"), run_id),
            ("manifest trade_date", payload.get("trade_date"), authoritative_trade_date),
            ("stage run_id", stage.get("run_id"), run_id),
            ("stage trade_date", stage.get("trade_date"), authoritative_trade_date),
            ("stage kind", stage.get("kind"), authoritative_kind),
        ):
            if actual in (None, "") or str(actual) != str(expected):
                identity_errors.append(f"{label} does not match immutable ledger identity")
        for label, actual, expected in (
            ("stage provider_key_id", stage.get("provider_key_id"), authoritative_provider_key_id),
            ("stage provider_chat_hash", stage.get("provider_chat_hash"), authoritative_provider_chat_hash),
        ):
            if actual not in (None, "") and str(actual) != str(expected):
                identity_errors.append(f"{label} does not match immutable ledger trust root")
        stage_path = str(stage.get("path") or "").strip()
        if not stage_path or Path(stage_path).resolve() != configured_path:
            identity_errors.append("historical ledger recovery path mismatch")
        manifest_stage = payload.get("historical_ledger")
        if isinstance(manifest_stage, Mapping):
            manifest_path_claim = str(manifest_stage.get("path") or "").strip()
            if not manifest_path_claim or Path(manifest_path_claim).resolve() != configured_path:
                identity_errors.append("manifest historical ledger path mismatch")
        else:
            identity_errors.append("manifest historical ledger identity is missing")
        trade_date = authoritative_trade_date
        if not trade_date:
            continue
        if stage_state in {"COMMITTED", "DISABLED", ""} and not identity_errors:
            continue
        if ledger_status == "SUCCEEDED" and not identity_errors:
            continue
        if ledger_status == "ABANDONED" and any(
            str(item.get("audit_type") or "") == "LATE_DELIVERY_AFTER_GENERATION_ADVANCE"
            for item in ledger.recovery_audit(run_id)
        ):
            # A generation-advanced late receipt already has a terminal audit
            # decision.  Never send again or append another startup error.
            continue
        delivery, sidecar, conflicts = _delivery_metadata(payload, run_dir=run_dir)
        if isinstance(delivery, Mapping):
            if str(delivery.get("run_id") or "") != run_id:
                conflicts.append("delivery.run_id")
            if str(delivery.get("trade_date") or "") != authoritative_trade_date:
                conflicts.append("delivery.trade_date")
            if str(delivery.get("kind") or "") != authoritative_kind:
                conflicts.append("delivery.kind")
            for label, actual, expected in (
                ("delivery.provider_key_id", delivery.get("provider_key_id"), authoritative_provider_key_id),
                ("delivery.provider_chat_hash", delivery.get("provider_chat_hash"), authoritative_provider_chat_hash),
            ):
                if actual not in (None, "") and str(actual) != str(expected):
                    conflicts.append(label)
        conflicts.extend(identity_errors)
        scope_records, scope_error = _scan_delivery_scope(
            delivery_store,
            run_id=run_id,
            trade_date=trade_date,
            kind=authoritative_kind,
        )
        if identity_errors:
            scope_error = "; ".join(identity_errors + ([scope_error] if scope_error else []))
        verified, verify_reason, verify_details = _strict_receipt_verification(
            args=args,
            payload={**dict(payload), "run_id": run_id, "trade_date": trade_date},
            delivery=delivery,
            sidecar=sidecar,
            delivery_store=delivery_store,
            scope_records=scope_records,
            scope_error=scope_error,
            receipt_hmac_key=receipt_hmac_key,
        )
        if verified:
            outcome = "SENT"
        elif (
            not conflicts
            and _deterministic_not_sent(args, delivery)
            and not scope_records
            and not scope_error
        ):
            outcome = "NOT_SENT"
            verify_reason = "explicit runtime-consistent no-send"
        else:
            outcome = "DELIVERY_UNCERTAIN"
            if conflicts:
                verify_reason = "manifest and delivery sidecar identity conflict: " + ",".join(conflicts)
        if outcome == "DELIVERY_UNCERTAIN" and ledger_status == "DELIVERY_UNCERTAIN":
            # The ledger already records the unresolved state.  Do not emit a
            # second transition/audit row on every scheduler invocation.
            continue
        result: dict[str, Any]
        repair: dict[str, Any] | None = None
        proof: Mapping[str, Any] | None = None
        manifest_completion_reason = ""
        manifest_completion_failed = False
        try:
            if outcome == "SENT":
                if ledger_status == "ABANDONED":
                    # An immutable ABANDONED terminal manifest is not a
                    # success authority.  A later SENT receipt may be
                    # audited for manual resolution, but it must never
                    # revive the run or advance the historical ledger.
                    result = ledger.record_late_delivery_proof_failure(
                        run_id,
                        reason=(
                            "strict SENT receipt cannot revive immutable "
                            "ABANDONED manifest; manual resolution required"
                        ),
                        proof_digest="",
                    )
                    ledger_status = str(result.get("status") or ledger_status)
                else:
                    # A receipt alone cannot promote a failed/uncertain run.
                    # Only a terminal SUCCEEDED manifest authorizes the
                    # unified ledger commit path.  The sole non-terminal
                    # recovery case is a crash after SENT: complete the
                    # COMPLETING manifest only after the pending pointer and
                    # canonical report evidence are revalidated.
                    if status == "COMPLETING":
                        if ledger_status not in {"PROPOSED", "DELIVERY_UNCERTAIN"}:
                            # A durable FAILED/ABANDONED (or other terminal)
                            # ledger row cannot be reinterpreted as a crash
                            # window.  Leave the manifest/ledger pair for
                            # manual resolution instead of manufacturing a
                            # new SUCCEEDED manifest.
                            continue
                        completed_manifest, manifest_completion_reason = _complete_crash_after_sent_manifest(
                            args,
                            payload,
                            manifest_path=manifest_path,
                            run_dir=run_dir,
                            run_id=run_id,
                            trade_date=trade_date,
                            delivery=delivery or {},
                        )
                        if completed_manifest is None:
                            if ledger_status == "PROPOSED":
                                result = ledger.mark_delivery_uncertain(
                                    run_id,
                                    reason=manifest_completion_reason or "crash-after-SENT evidence is incomplete",
                                )
                                manifest_completion_failed = True
                            else:
                                continue
                        else:
                            status = "SUCCEEDED"
                    if manifest_completion_failed:
                        # The proposal is now durably uncertain; do not fall
                        # through to any commit/reconciliation branch.
                        pass
                    elif status != "SUCCEEDED":
                        # FAILED, ABANDONED, and DELIVERY_UNCERTAIN manifests
                        # are terminal evidence of an unresolved run; never
                        # fabricate SUCCEEDED by calling ledger.commit.
                        if ledger_status == "PROPOSED":
                            result = ledger.mark_delivery_uncertain(
                                run_id,
                                reason="SENT receipt conflicts with non-SUCCEEDED manifest",
                            )
                        else:
                            continue
                    elif ledger_status == "DELIVERY_UNCERTAIN":
                        ledger.reconcile_delivery(
                            run_id,
                            delivered=True,
                            reason="strict Telegram SENT receipt reconciled after terminal SUCCEEDED manifest",
                        )
                        result = ledger.commit(
                            run_id=run_id,
                            terminal_status="SUCCEEDED",
                            delivery_state="SENT",
                            coverage_passed=True,
                        )
                    elif ledger_status == "PROPOSED":
                        result = ledger.commit(
                            run_id=run_id,
                            terminal_status="SUCCEEDED",
                            delivery_state="SENT",
                            coverage_passed=True,
                        )
                    else:
                        continue
            elif outcome == "NOT_SENT":
                if status in {"FAILED", "FAILED_PREFLIGHT", "ABANDONED"} and ledger_status == "PROPOSED":
                    result = ledger.abandon(
                        run_id,
                        reason="explicit runtime-consistent no-send failed supervisor manifest",
                    )
                elif status == "SUCCEEDED" and ledger_status == "DELIVERY_UNCERTAIN":
                    ledger.reconcile_delivery(
                        run_id,
                        delivered=False,
                        reason="runtime-consistent explicit no-send after terminal SUCCEEDED manifest",
                    )
                    result = ledger.commit(
                        run_id=run_id,
                        terminal_status="SUCCEEDED",
                        delivery_state="NOT_SENT",
                        coverage_passed=True,
                    )
                elif ledger_status == "DELIVERY_UNCERTAIN":
                    # An unresolved delivery remains unresolved when the
                    # manifest is not a terminal success authority.
                    result = ledger.reconcile_delivery(
                        run_id,
                        delivered=False,
                        reason="runtime-consistent explicit no-send during startup recovery",
                    )
                elif status == "SUCCEEDED" and ledger_status == "PROPOSED":
                    result = ledger.commit(
                        run_id=run_id,
                        terminal_status="SUCCEEDED",
                        delivery_state="NOT_SENT",
                        coverage_passed=True,
                    )
                elif status != "SUCCEEDED" and ledger_status == "PROPOSED":
                    # A COMPLETING/FAILED/ABANDONED manifest is not a success
                    # authority even when the runtime proves no outbound send.
                    result = ledger.mark_delivery_uncertain(
                        run_id,
                        reason="no-send evidence lacks terminal SUCCEEDED manifest",
                    )
                else:
                    continue
            else:
                result = ledger.mark_delivery_uncertain(
                    run_id,
                    reason=verify_reason or "Telegram delivery outcome is unresolved",
                )
        except HistoricalLedgerError as exc:
            if outcome == "SENT" and ledger_status == "ABANDONED":
                # Strict receipt verification and the ledger's independent
                # proof/HMAC re-check are separate trust boundaries.  A
                # failure here is durable, audited uncertainty—not a silently
                # swallowed terminal row—so a later valid proof remains
                # recoverable.
                result = ledger.record_late_delivery_proof_failure(
                    run_id,
                    reason=f"late delivery proof rejected: {type(exc).__name__}",
                    proof_digest=str((proof or {}).get("proof_digest") or "") if isinstance(proof, Mapping) else "",
                )
                recovered.append(result)
                _atomic_json(
                    run_dir / "historical_ledger_recovery.json",
                    {
                        "schema_version": "a_share_historical_delivery_recovery_v2",
                        "run_id": run_id,
                        "trade_date": trade_date,
                        "manifest_status": status,
                        "state": "DELIVERY_UNCERTAIN",
                        "delivery_state": "DELIVERY_UNCERTAIN",
                        "reason": str(exc),
                        "verification": verify_details,
                        "repair": None,
                        "transition": result,
                    },
                )
                continue
            # A terminal/idempotent ledger row is not evidence to reinterpret a
            # contradictory manifest.  Leave the durable run state untouched.
            if ledger.run(run_id) is not None and str(ledger.run(run_id).get("terminal_status") or "").upper() in {
                "SUCCEEDED", "ABANDONED", "DELIVERY_UNCERTAIN"
            }:
                continue
            raise
        recovered.append(result)
        recovery_state = "COMMITTED" if outcome in {"SENT", "NOT_SENT"} and str(result.get("status") or "").upper() in {"SUCCEEDED", "RECONCILED"} else str(result.get("status") or outcome)
        recovery_payload = {
            "schema_version": "a_share_historical_delivery_recovery_v2",
            "run_id": run_id,
            "trade_date": trade_date,
            "manifest_status": status,
            "state": recovery_state,
            "delivery_state": outcome,
            "reason": verify_reason,
            "verification": verify_details,
            "repair": repair,
            "transition": result,
        }
        _atomic_json(
            run_dir / ("historical_ledger_commit.json" if recovery_state == "COMMITTED" else "historical_ledger_recovery.json"),
            recovery_payload,
        )
    return recovered


def _recover_historical_ledger_successes(args: argparse.Namespace) -> list[dict[str, Any]]:
    return _recover_historical_ledger_delivery(
        args,
        allowed_statuses={"SUCCEEDED", "COMPLETING", "ABANDONED", "DELIVERY_UNCERTAIN", "UNCERTAIN"},
    )


def _recover_historical_ledger_failures(args: argparse.Namespace) -> list[dict[str, Any]]:
    return _recover_historical_ledger_delivery(
        args,
        allowed_statuses={"FAILED", "FAILED_PREFLIGHT", "FAILED_COVERAGE", "COMPLETING", "ABANDONED", "DELIVERY_UNCERTAIN", "UNCERTAIN"},
    )


def _run_id(trade_date: str) -> str:
    return f"{trade_date.replace('-', '')}-{now_shanghai().strftime('%H%M%S')}-{uuid.uuid4().hex[:12]}"


def _cache_only_preflight(
    args: argparse.Namespace,
    *,
    cache_preflight_path: Path | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, bool]]:
    """Inspect the cache before any ledger object/recovery is touched.

    The result is cached on the args namespace for the duration of one
    supervisor invocation.  The open-day preflight can therefore persist the
    already-read report without reopening every cache file.
    """

    cached = getattr(args, "_cache_preflight_cache", None)
    if isinstance(cached, tuple) and len(cached) == 3:
        health, inventory, checks = cached
        if cache_preflight_path is not None and isinstance(health, Mapping):
            _atomic_json(cache_preflight_path, health)
        return health, dict(inventory), dict(checks)
    expected = getattr(args, "expected_stock_count", None)
    inventory: dict[str, Any] = {
        "schema_version": "a_share_daily_cache_inventory_v1",
        "files": [],
    }
    if expected is None:
        result = (None, inventory, {})
        setattr(args, "_cache_preflight_cache", result)
        return result
    checks: dict[str, bool] = {}
    health: dict[str, Any] | None = None
    try:
        with args.universe_csv.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        symbols = [
            normalize_cn_symbol(str(row.get("symbol") or row.get("code") or "").strip().lower())
            for row in rows
        ]
        checks["universe_count"] = len(rows) == int(expected)
        checks["universe_unique_legal"] = len(set(symbols)) == len(symbols) and all(bool(value) for value in symbols)
        if getattr(args, "scoped_delivery_validation", False):
            try:
                ordered_rows = sorted(
                    rows,
                    key=lambda row: normalize_cn_symbol(
                        str(row.get("symbol") or row.get("code") or "")
                        .strip()
                        .lower()
                    ),
                )
                args.validation_scope = bind_scoped_validation_scope(
                    getattr(args, "validation_scope", {}) or {},
                    ordered_rows,
                    production_expected_stock_count=int(
                        getattr(args, "production_expected_stock_count", expected)
                    ),
                )
                checks["scoped_validation_scope"] = True
            except (RuntimeError, TypeError, ValueError):
                checks["scoped_validation_scope"] = False
        cache_level = str(getattr(args, "cache_base_level", "5M") or "5M").upper()
        health = inspect_cache_health(
            cache_root=args.cache_root,
            symbols=symbols,
            base_level=cache_level,
            bar_time_semantics="end",
            market="cn_sh_sz",
            min_rows=1 if bool(getattr(args, "test_mode", False)) else 800,
            require_exact_set=True,
        )
        if cache_preflight_path is not None:
            _atomic_json(cache_preflight_path, health)
        checks["cache_file_count"] = int(health.get("actual_file_count") or 0) == int(expected)
        checks["cache_basename_set"] = int(health.get("unexpected_file_count") or 0) == 0
        checks["cache_structure"] = bool(health.get("passed"))
        valid_inventory_files = [
            {
                "path": str(item.get("file") or ""),
                "size": int(item.get("size") or 0),
                "sha256": str(item.get("sha256") or ""),
            }
            for item in health.get("files") or []
            if item.get("sha256")
        ]
        checks["cache_self_inventory"] = bool(
            valid_inventory_files
            and len(valid_inventory_files) == int(expected)
            and all(item["size"] > 0 and len(item["sha256"]) == 64 for item in valid_inventory_files)
        )
        inventory["files"] = valid_inventory_files
        inventory["file_count"] = len(valid_inventory_files)
        inventory["digest"] = hashlib.sha256(
            _canonical_json(valid_inventory_files).encode("utf-8")
        ).hexdigest()
        inventory_path = getattr(args, "expected_cache_inventory", None)
        if inventory_path and inventory_path.is_file():
            try:
                json.loads(inventory_path.read_text(encoding="utf-8"))
                checks["rolling_inventory_parseable"] = True
            except (OSError, json.JSONDecodeError):
                checks["rolling_inventory_parseable"] = False
        else:
            checks["rolling_inventory_parseable"] = True
    except Exception as exc:
        # Even a malformed universe, missing cache directory, or decoder
        # exception must leave a durable in-memory health report.  The open
        # day wrapper persists this exact object atomically and binds its
        # SHA/path into the terminal manifest; it must not re-open the cache
        # to reconstruct failure evidence after the exception.
        health = {
            "schema_version": "a_share_daily_cache_health_v1",
            "passed": False,
            "cache_root": str(getattr(args, "cache_root", "")),
            "failure": {
                "type": type(exc).__name__,
                "reason": str(exc),
            },
            "checks": dict(checks),
            "files": list(inventory.get("files") or []),
            "actual_file_count": len(inventory.get("files") or []),
            "unexpected_file_count": 0,
        }
        checks.update(
            {
                "universe_count": False,
                "universe_unique_legal": False,
                "cache_file_count": False,
                "cache_basename_set": False,
                "cache_structure": False,
                "cache_self_inventory": False,
                "rolling_inventory_parseable": False,
            }
        )
        health["checks"] = dict(checks)
        if cache_preflight_path is not None:
            _atomic_json(cache_preflight_path, health)
    result = (health, inventory, checks)
    setattr(args, "_cache_preflight_cache", result)
    return result


def _preflight(
    args: argparse.Namespace,
    *,
    require_telegram: bool,
    cache_preflight_path: Path | None = None,
) -> dict[str, Any]:
    _cache_health, self_inventory, cache_checks = _cache_only_preflight(
        args,
        cache_preflight_path=cache_preflight_path,
    )
    checks = {
        "child_script": args.child_script.is_file(),
        "config": args.config.is_file(),
        "universe_csv": args.universe_csv.is_file(),
        "rust_bin": args.rust_bin.is_file(),
        "cache_root": args.cache_root.is_dir(),
        "production_local": bool(getattr(args, "production_config_loaded", False)),
    }
    if require_telegram and getattr(args, "telegram_enabled", True):
        checks["telegram_config"] = args.telegram_config.is_file()
    if getattr(args, "historical_ledger_enabled", False):
        ledger_path = Path(getattr(args, "historical_ledger_path", args.state_root / "historical_ledger.sqlite"))
        if getattr(args, "historical_ledger_bootstrap", False):
            checks["historical_ledger_bootstrap_no_send"] = bool(args.no_send)
        else:
            try:
                ledger = HistoricalLedger(ledger_path)
                metadata = ledger.metadata()
                if (
                    not getattr(args, "historical_ledger_bootstrap", False)
                    and str(metadata.get("generation") or "").strip()
                ):
                    # The DB generation is authoritative after bootstrap;
                    # the overlay token is only a seed for initialization.
                    args.historical_ledger_base_generation = str(
                        metadata["generation"]
                    )
                expected_generation = str(
                    getattr(args, "historical_ledger_base_generation", "") or ""
                )
                checks["historical_ledger_initialized"] = (
                    metadata.get("generation") == expected_generation
                    and metadata.get("rules_fingerprint") == str(getattr(args, "historical_ledger_rules_fingerprint", ""))
                    and (
                        getattr(args, "historical_ledger_bootstrap", False)
                        or metadata.get("bootstrap_complete") == "true"
                    )
                    and bool(str(metadata.get("rule_epoch_semantic_digest") or "").strip())
                )
                if not getattr(args, "historical_ledger_bootstrap", False):
                    checks["historical_ledger_rules_fingerprint"] = (
                        str(getattr(args, "historical_ledger_rules_fingerprint", ""))
                        == historical_rules_fingerprint()
                    )
                if checks["historical_ledger_initialized"]:
                    checks["historical_ledger_integrity"] = bool(ledger.integrity_check().get("ok"))
            except HistoricalLedgerError:
                checks["historical_ledger_initialized"] = False
                checks["historical_ledger_integrity"] = False
    checks.update(cache_checks)
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise RuntimeError("preflight failed: " + ", ".join(failed))
    # Keep the record useful without serializing config/token contents.
    return {"checks": checks, "self_inventory": self_inventory, "python": sys.executable, "cwd": str(REPO_ROOT)}


def _apply_local_overlay(args: argparse.Namespace) -> None:
    """Apply and validate the complete production-local contract."""
    args.production_config_loaded = False
    args.telegram_enabled = True
    args.historical_ledger_enabled = False
    args.scan_expected_stock_count = getattr(args, "expected_stock_count", None)
    args.production_expected_stock_count = 5018
    args.validation_scope = None
    args.historical_ledger_path = args.state_root / "historical_ledger.sqlite"
    args.historical_ledger_base_generation = ""
    args.historical_ledger_bootstrap_generation = ""
    args.historical_ledger_rules_fingerprint = ""
    if args.historical_ledger_bootstrap and not args.no_send:
        raise RuntimeError("historical_ledger_bootstrap requires --no-send")
    args.test_mode = bool(getattr(args, "test_mode", False))
    # Always inspect the main scanner config, even when an overlay is absent.
    # Production must have one and only one causal capability source.
    if args.config.is_file():
        try:
            main_config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"main scanner config cannot be read: {args.config}") from exc
        main_ledgers = _nonempty_ledger_fields(main_config)
        if main_ledgers:
            raise RuntimeError(
                "main scanner config must not inject anchor ledgers: "
                + ", ".join(main_ledgers)
            )
    # Do not discover a repository-local production overlay implicitly.  A
    # caller that wants the production contract must pass --production-local
    # explicitly; omission is essential for isolated CLI/test invocations.
    path = args.production_local
    if path is None:
        if getattr(args, "scoped_delivery_validation", False):
            raise RuntimeError(
                "scoped_delivery_validation requires explicit --production-local"
            )
        return
    if not path.is_file():
        raise RuntimeError(f"production local config missing: {path}")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, Mapping):
        raise RuntimeError("production local config must be an object")
    required = {
        "schema_version", "timezone", "calendar_path", "cache_root", "state_root",
        "runtime_root", "output_root", "telegram", "child_entrypoint", "timeout_seconds",
        "no_auto_trading", "causal_observer", "universe_path", "rust_bin",
        "expected_stock_count",
    }
    missing = sorted(name for name in required if name not in payload)
    if missing:
        raise RuntimeError("production local config missing fields: " + ", ".join(missing))
    if str(payload.get("schema_version")) != "a_share_production_config_v1" or str(payload.get("timezone")) != "Asia/Shanghai":
        raise RuntimeError("production local schema/timezone mismatch")
    if payload.get("no_auto_trading") is not True:
        raise RuntimeError("no_auto_trading must remain true")
    causal = payload.get("causal_observer")
    if not isinstance(causal, Mapping) or causal.get("enabled") is not False or str(causal.get("status") or "") != "disabled_until_verified_online_prefix_ledger":
        raise RuntimeError("causal_observer must be explicitly disabled")

    forbidden_ledgers = _nonempty_ledger_fields(payload)
    if forbidden_ledgers:
        raise RuntimeError(
            "production local config must not inject anchor ledgers: "
            + ", ".join(forbidden_ledgers)
        )

    def resolve(value: Any, current: Path) -> Path:
        candidate = Path(str(value or current))
        return (REPO_ROOT / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()

    if payload.get("calendar_path"):
        args.calendar = resolve(payload["calendar_path"], args.calendar)
    if payload.get("cache_root"):
        args.cache_root = resolve(payload["cache_root"], args.cache_root)
    if payload.get("universe_path"):
        args.universe_csv = resolve(payload["universe_path"], args.universe_csv)
    if payload.get("rust_bin"):
        args.rust_bin = resolve(payload["rust_bin"], args.rust_bin)
    if payload.get("state_root"):
        args.state_root = resolve(payload["state_root"], args.state_root)
    if payload.get("runtime_root"):
        args.runtime_root = resolve(payload["runtime_root"], args.runtime_root)
    if payload.get("output_root"):
        args.output_root = resolve(payload["output_root"], args.output_root)
    telegram = payload.get("telegram")
    if not isinstance(telegram, Mapping) or not isinstance(telegram.get("enabled"), bool):
        raise RuntimeError("telegram.enabled must be an explicit boolean")
    args.telegram_enabled = bool(telegram["enabled"])
    if isinstance(telegram, Mapping) and telegram.get("config_path"):
        args.telegram_config = resolve(telegram["config_path"], args.telegram_config)
    if isinstance(telegram, Mapping) and telegram.get("delivery_state"):
        args.telegram_state_path = resolve(telegram["delivery_state"], args.state_root / "telegram_delivery.json")
    args.expected_stock_count = int(payload["expected_stock_count"])
    args.test_mode = bool(payload.get("test_mode", args.test_mode))
    args.production_expected_stock_count = args.expected_stock_count
    if (
        not getattr(args, "scoped_delivery_validation", False)
        and args.expected_stock_count != 5018
    ):
        raise RuntimeError(
            "production expected_stock_count is fixed at 5018; use explicit scoped delivery validation for small pools"
        )
    if (
        not getattr(args, "scoped_delivery_validation", False)
        and (
            int(getattr(args, "offset", 0) or 0) != 0
            or (
                args.limit is not None
                and int(args.limit) != int(args.expected_stock_count)
            )
        )
    ):
        raise RuntimeError(
            "production small-pool scans require --scoped-delivery-validation"
        )
    if args.test_mode and not args.no_send:
        raise RuntimeError("test_mode requires --no-send")
    args.expected_cache_inventory = resolve(payload["expected_cache_inventory"], args.cache_root / "inventory.json") if payload.get("expected_cache_inventory") else None
    args.cache_base_level = str(payload.get("cache_base_level") or "5M").upper()
    args.child_script = resolve(payload["child_entrypoint"], args.child_script)
    if args.child_script.resolve() != DEFAULT_CHILD.resolve():
        raise RuntimeError("production child_entrypoint is locked to scripts/a_share/run_daily_recommendation.py")
    ledger = payload.get("historical_ledger")
    if ledger is not None:
        if not isinstance(ledger, Mapping) or not isinstance(ledger.get("enabled"), bool):
            raise RuntimeError("historical_ledger.enabled must be an explicit boolean")
        args.historical_ledger_enabled = bool(ledger["enabled"])
        if ledger.get("path"):
            args.historical_ledger_path = resolve(ledger["path"], args.state_root / "historical_ledger.sqlite")
        args.historical_ledger_base_generation = str(ledger.get("base_generation") or "").strip()
        args.historical_ledger_bootstrap_generation = args.historical_ledger_base_generation
        args.historical_ledger_rules_fingerprint = str(ledger.get("rules_fingerprint") or "").strip()
        if args.historical_ledger_enabled and (
            not args.historical_ledger_base_generation or not args.historical_ledger_rules_fingerprint
        ):
            raise RuntimeError("historical_ledger requires base_generation and rules_fingerprint")
        if (
            args.historical_ledger_enabled
            and args.historical_ledger_rules_fingerprint != historical_rules_fingerprint()
        ):
            raise RuntimeError(
                "historical_ledger.rules_fingerprint does not match the official code fingerprint"
            )
        if args.historical_ledger_bootstrap and not args.no_send:
            raise RuntimeError("historical_ledger_bootstrap requires --no-send")
    if getattr(args, "scoped_delivery_validation", False):
        limit = args.limit
        offset = int(getattr(args, "offset", 0) or 0)
        production_expected = int(args.production_expected_stock_count)
        if args.test_mode or args.historical_ledger_bootstrap:
            raise RuntimeError(
                "scoped_delivery_validation disallows test or bootstrap mode"
            )
        if not args.telegram_enabled:
            raise RuntimeError(
                "scoped_delivery_validation requires telegram.enabled=true"
            )
        if production_expected != 5018:
            raise RuntimeError(
                "scoped production expected_stock_count is fixed at 5018"
            )
        if limit is None or int(limit) <= 0:
            raise RuntimeError(
                "scoped_delivery_validation requires a positive --limit"
            )
        if offset < 0 or offset + int(limit) > production_expected:
            raise RuntimeError(
                "scoped delivery stock slice is outside production bounds"
            )
        # Preflight remains bound to the full production pool.  Only the child
        # scan expectation is narrowed for this delivery validation.
        args.scan_expected_stock_count = int(limit)
        args.validation_scope = {
            "mode": "scoped_delivery_validation",
            "offset": offset,
            "limit": int(limit),
            "scan_expected_stock_count": int(limit),
            "production_expected_stock_count": production_expected,
        }
        # A scoped validation must never construct, recover, or commit a
        # historical-ledger proposal, even though the production overlay has
        # one configured for the full-pool run.
        args.historical_ledger_enabled = False
    else:
        args.scan_expected_stock_count = args.expected_stock_count
        if not args.test_mode and not args.historical_ledger_enabled:
            raise RuntimeError("production historical_ledger.enabled must be true")
    configured_timeout = payload.get("timeout_seconds")
    if not args.test_mode and configured_timeout not in (None, ""):
        if float(configured_timeout) != float(DEFAULT_TIMEOUT_SECONDS):
            raise RuntimeError("production timeout_seconds is fixed at 14400 and cannot be overridden")
        args.timeout_seconds = float(DEFAULT_TIMEOUT_SECONDS)
    elif args.test_mode and configured_timeout not in (None, ""):
        args.timeout_seconds = min(float(configured_timeout), float(DEFAULT_TIMEOUT_SECONDS))
    else:
        args.timeout_seconds = float(DEFAULT_TIMEOUT_SECONDS)
    if args.child_script.resolve() != DEFAULT_CHILD.resolve():
        raise RuntimeError(
            "production child_entrypoint is locked to "
            f"{DEFAULT_CHILD.resolve()}"
        )
    args.production_local = path.resolve()
    args.production_config_loaded = True


def _refresh_historical_ledger_generation(args: argparse.Namespace) -> str:
    """Refresh the child CAS base from SQLite while the supervisor lock is held.

    The production overlay's generation is only a bootstrap seed.  After a
    successful commit the durable ``generation`` is the sole next-day base;
    reusing the static config token would make every second trading day stale.
    """

    if not getattr(args, "historical_ledger_enabled", False):
        return ""
    ledger = HistoricalLedger(
        Path(
            getattr(
                args,
                "historical_ledger_path",
                args.state_root / "historical_ledger.sqlite",
            )
        )
    )
    metadata = ledger.metadata()
    rules = str(getattr(args, "historical_ledger_rules_fingerprint", "") or "").strip()
    if rules and str(metadata.get("rules_fingerprint") or "") not in {"", rules}:
        raise LedgerIntegrityError("historical ledger rules fingerprint mismatch")
    current = str(metadata.get("generation") or metadata.get("base_generation") or "").strip()
    if not current:
        # A bootstrap invocation may legitimately create the database in the
        # child stage; retain only the explicit seed until that point.
        current = str(
            getattr(args, "historical_ledger_bootstrap_generation", "") or ""
        ).strip()
    if not current:
        raise LedgerBootstrapRequired("historical ledger generation is unavailable")
    if not getattr(args, "historical_ledger_bootstrap", False):
        if metadata.get("bootstrap_complete") != "true":
            raise LedgerBootstrapRequired("historical ledger bootstrap is incomplete")
        ledger.integrity_check()
    args.historical_ledger_base_generation = current
    return current


def _validate_reports(child: Mapping[str, Any], *, run_dir: Path, trade_date: str, run_id: str, output_dir: Path) -> dict[str, dict[str, Any]]:
    files = child.get("files")
    if not isinstance(files, Mapping):
        raise ArtifactValidationError("child manifest has no report files")
    missing = [key for key in REQUIRED_REPORT_KEYS if not files.get(key)]
    if missing:
        raise ArtifactValidationError("required report keys missing: " + ", ".join(missing))
    resolved: dict[str, Path] = {}
    expected_hashes: dict[str, str] = {}
    suffixes = {"json": ".json", "csv": ".csv", "html": ".html", "summary": ".json", "results": ".json", "failures": ".csv"}
    fixed_names = {"json": "daily_candidates.json", "csv": "daily_candidates.csv", "html": "daily_candidates.html", "summary": "scan_summary.json", "results": "scan_results.json", "failures": "scan_failures.csv"}
    for key in REQUIRED_REPORT_KEYS:
        raw_value = files[key]
        if isinstance(raw_value, Mapping):
            raw_path = raw_value.get("path")
            if raw_value.get("sha256"):
                expected_hashes[key] = str(raw_value["sha256"])
        else:
            raw_path = raw_value
        path = Path(str(raw_path))
        if not path.is_absolute():
            path = run_dir / path
        resolved[key] = path.resolve()
        if path.suffix.lower() != suffixes[key]:
            raise ArtifactValidationError(f"report suffix mismatch for {key}: {path}")
        if path.name != fixed_names[key]:
            raise ArtifactValidationError(f"report filename mismatch for {key}: {path.name}")
        # Reports are the six canonical outputs, not arbitrary descendants of
        # an output tree.  Accepting ``output_dir/subdir/report.json`` lets a
        # child manifest smuggle an unverified alternate report surface.
        if path.parent.resolve() != output_dir.resolve():
            raise ArtifactValidationError(f"report must be directly under current output root: {path}")
        if str(trade_date) not in path.parts:
            raise ArtifactValidationError(f"report path is not bound to trade date: {path}")
    if len({str(path) for path in resolved.values()}) != len(REQUIRED_REPORT_KEYS):
        raise ArtifactValidationError("report artifacts must be six distinct paths")
    if str(child.get("trade_date") or trade_date) != str(trade_date):
        raise ArtifactValidationError("child trade_date does not match supervisor")
    if str(child.get("run_id") or run_id) != str(run_id):
        raise ArtifactValidationError("child run_id does not match supervisor")
    validated = validate_artifacts(resolved, expected_sha256=expected_hashes)
    # Verify the summary is structurally publishable and the candidate JSON is
    # the expected schema; no report is published if either check fails.
    try:
        summary = json.loads(resolved["summary"].read_text(encoding="utf-8"))
        candidates = json.loads(resolved["json"].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ArtifactValidationError("report JSON cannot be parsed") from exc
    if not isinstance(summary, Mapping) or not isinstance(candidates, Mapping):
        raise ArtifactValidationError("report JSON roots must be objects")
    if summary.get("publishable") is not True:
        raise ArtifactValidationError("scan coverage gate is not publishable")
    if str(candidates.get("schema_version") or "") not in {
        "a_share_official_bsp_candidates_v1",
        "a_share_official_bsp_candidates_v2",
    }:
        raise ArtifactValidationError("candidate report schema mismatch")
    if str(candidates.get("trade_date") or "") != str(trade_date):
        raise ArtifactValidationError("candidate report trade_date mismatch")
    canonical_candidates, canonical_sell_signals = _validated_report_candidate_lanes(
        candidates
    )
    # ``daily_candidates.json`` is the sole candidate authority.  The CSV and
    # HTML files are accepted only when their complete fixed projections match
    # this list, including row count and order.
    if not _csv_matches_canonical_candidates(resolved["csv"], canonical_candidates):
        raise ArtifactValidationError("canonical CSV candidate projection mismatch")
    try:
        html_text = resolved["html"].read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ArtifactValidationError("canonical HTML candidate report cannot be read") from exc
    if not _html_matches_canonical_candidates(
        html_text,
        canonical_candidates,
        sell_signals=canonical_sell_signals,
    ):
        raise ArtifactValidationError("canonical HTML candidate projection mismatch")
    summary_meta = summary.get("meta") if isinstance(summary, Mapping) else None
    if isinstance(summary_meta, Mapping) and str(summary_meta.get("trade_date") or trade_date) != str(trade_date):
        raise ArtifactValidationError("summary report trade_date mismatch")
    return validated


_CAUSAL_LANE_KEYS = {
    "current_growth_events",
    "current_events",
    "realtime_events",
    "causal_events",
    "current_growth_candidates",
    "realtime_candidates",
}
_CAUSAL_LANE_FIELDS = {"analysis_lane", "analysis_state", "source", "lane"}
_HISTORICAL_KEYS = {
    "historical_morphology",
    "historical_morphology_events",
    "historical_candidates",
}
_POSITIVE_CAUSAL_SCALARS = {
    "current_second_class_publishable",
    "causal_observer_ready",
    "current_2b_2s_status",
    "current_2b_2s_count",
    "current_second_class_count",
    "realtime_2b_2s_count",
}


class _CandidateTableParser(HTMLParser):
    """Collect the writer's single candidate table without trusting markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict[str, Any]] = []
        self.invalid = False
        self._table: dict[str, Any] | None = None
        self._section: str | None = None
        self._row: dict[str, Any] | None = None
        self._cell: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            if self._table is not None:
                self.invalid = True
                return
            self._table = {"header_rows": [], "data_rows": []}
            self._section = None
        elif tag in {"thead", "tbody"}:
            if self._table is None or self._section is not None:
                self.invalid = True
            else:
                self._section = tag[1:]
        elif tag == "tr":
            if self._table is None or self._row is not None:
                self.invalid = True
            else:
                self._row = {"kind": None, "cells": []}
        elif tag in {"th", "td"}:
            if self._row is None or self._cell is not None:
                self.invalid = True
            else:
                kind = "header" if tag == "th" else "data"
                if self._row["kind"] not in (None, kind):
                    self.invalid = True
                self._row["kind"] = kind
                self._cell = {
                    "tag": tag,
                    "attrs": {str(key).lower(): str(value or "") for key, value in attrs},
                    "text": [],
                }

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"th", "td"} and self._row is not None and self._cell is not None:
            if tag != self._cell.get("tag"):
                self.invalid = True
            self._row["cells"].append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._section not in {"head", "body"} or not self._row["cells"]:
                self.invalid = True
            elif self._row["kind"] == "header":
                if self._section != "head":
                    self.invalid = True
                self._table["header_rows"].append(self._row)
            elif self._row["kind"] == "data":
                if self._section != "body":
                    self.invalid = True
                self._table["data_rows"].append(self._row)
            self._row = None
        elif tag in {"thead", "tbody"}:
            expected = tag[1:]
            if self._section != expected:
                self.invalid = True
            self._section = None
        elif tag == "table":
            if self._table is None or self._row is not None or self._section is not None:
                self.invalid = True
            else:
                self.tables.append(self._table)
                self._table = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"].append(data)

    @staticmethod
    def _text(cell: Mapping[str, Any]) -> str:
        return "".join(str(item) for item in cell.get("text") or []).strip()

    def finish(self) -> None:
        if self._table is not None or self._row is not None or self._cell is not None:
            self.invalid = True


def _html_candidate_projection(candidate: Mapping[str, Any]) -> list[str]:
    target_price, target_space, target_basis = _target_display_values(candidate)
    reference_price = _target_reference_price(candidate)
    label = str(
        candidate.get("bsp_code")
        or candidate.get("bsp_label")
        or candidate.get("buy_label")
        or candidate.get("buy_type")
        or ""
    )
    return [
        # Mirror ``report._candidate_rows`` exactly.  In particular, do not
        # turn an explicit zero/None into a different string than the writer
        # emits; the HTML surface is a strict presentation of canonical JSON.
        str(candidate.get("rank", "")),
        str(candidate.get("symbol", "")),
        str(candidate.get("name") or ""),
        str(candidate.get("side_label") or ""),
        label + (f" {candidate.get('bsp_label')}" if candidate.get("bsp_code") and candidate.get("bsp_label") else ""),
        str(candidate.get("candidate_bucket_label") or ""),
        str(candidate.get("analysis_lane", "")),
        str(candidate.get("analysis_state", "")),
        str(candidate.get("readiness_status", "")),
        str(candidate.get("first_observed_trade_date", "")),
        str(candidate.get("event_time", "")),
        str(candidate.get("event_price", "")),
        reference_price,
        target_price,
        target_space,
        target_basis,
    ]


def _html_sell_projection(signal: Mapping[str, Any]) -> list[str]:
    """Return the exact sell-summary row emitted by ``report.py``."""
    row = _flat_candidate(signal)
    target_price, target_space, target_basis = _target_display_values(signal)
    reference_price = _target_reference_price(signal)
    return [
        str(row.get("symbol", "")),
        str(row.get("name", "")),
        str(row.get("bsp_code", "")),
        str(row.get("signal_time") or row.get("confirmation_time")),
        str(row.get("signal_price", "")),
        str(row.get("fractal_confirmation_time", "")),
        str(row.get("event_time", "")),
        str(row.get("event_price", "")),
        reference_price,
        target_price,
        target_space,
        target_basis,
    ]


def _html_matches_canonical_candidates(
    html_text: str,
    candidates: Any,
    *,
    sell_signals: Any = None,
) -> bool:
    """Compare rendered candidate rows to canonical JSON rows.

    Empty/malformed presentation markup is tolerated only when the canonical
    candidate list is empty.  For non-empty lists every row and field must
    match; an injected extra row (including a current 2B/2S row) therefore
    cannot bypass the JSON gate.
    """
    if not isinstance(candidates, list) or any(not isinstance(item, Mapping) for item in candidates):
        return False
    if sell_signals is None:
        sell_signals = []
    if not isinstance(sell_signals, list) or any(
        not isinstance(item, Mapping) for item in sell_signals
    ):
        return False
    expected = [_html_candidate_projection(dict(item)) for item in candidates]
    expected_sell_rows = [
        _html_sell_projection(dict(item)) for item in sell_signals
    ]
    parser = _CandidateTableParser()
    try:
        parser.feed(str(html_text))
        parser.close()
        parser.finish()
    except Exception:
        return False
    if parser.invalid or len(parser.tables) not in {1, 2}:
        return False
    if expected_sell_rows and len(parser.tables) != 2:
        return False
    if len(parser.tables) == 2:
        sell_table, table = parser.tables
        sell_headers = [
            "代码", "名称", "卖点", "首次发出", "信号价",
            "顶分型确认", "极值时间", "极值价格", "收盘参考价", "结构目标价",
            "距现价空间", "取价依据",
        ]
        sell_header_rows = sell_table.get("header_rows") or []
        sell_data_rows = sell_table.get("data_rows") or []
        if len(sell_header_rows) != 1:
            return False
        sell_header_cells = sell_header_rows[0].get("cells") or []
        if (
            len(sell_header_cells) != 12
            or [parser._text(cell) for cell in sell_header_cells] != sell_headers
            or any(cell.get("tag") != "th" or cell.get("attrs") for cell in sell_header_cells)
        ):
            return False
        if expected_sell_rows:
            if len(sell_data_rows) != len(expected_sell_rows):
                return False
            actual_sell_rows: list[list[str]] = []
            for sell_row in sell_data_rows:
                sell_cells = sell_row.get("cells") or []
                if (
                    len(sell_cells) != 12
                    or any(
                        cell.get("tag") != "td" or cell.get("attrs")
                        for cell in sell_cells
                    )
                ):
                    return False
                actual_sell_rows.append(
                    [parser._text(cell) for cell in sell_cells]
                )
            if actual_sell_rows != expected_sell_rows:
                return False
        else:
            if len(sell_data_rows) != 1:
                return False
            sell_cells = sell_data_rows[0].get("cells") or []
            if (
                len(sell_cells) != 1
                or sell_cells[0].get("tag") != "td"
                or dict(sell_cells[0].get("attrs") or {}) != {"colspan": "12"}
                or parser._text(sell_cells[0]) != "本次没有符合条件的卖点。"
            ):
                return False
    else:
        table = parser.tables[0]
    expected_headers = [
        "排名", "代码", "名称", "方向", "买卖点", "候选状态",
        "分析通道", "分析状态", "就绪状态", "首次观察交易日", "事件时间", "事件价",
        "收盘参考价", "结构目标价", "距现价空间", "取价依据",
    ]
    headers = table.get("header_rows") or []
    if len(headers) != 1:
        return False
    header_cells = headers[0].get("cells") or []
    if len(header_cells) != 16:
        return False
    if [parser._text(cell) for cell in header_cells] != expected_headers:
        return False

    data_rows = table.get("data_rows") or []
    if not expected:
        # ``report._candidate_rows`` emits one exact empty-state row.  The
        # table/header are required even for an empty candidate list; accepting
        # ``<html></html>`` would let a missing writer output pass the gate.
        if len(data_rows) != 1:
            return False
        cells = data_rows[0].get("cells") or []
        if len(cells) != 1:
            return False
        attrs = dict(cells[0].get("attrs") or {})
        classes = set(str(attrs.get("class") or "").split())
        return (
            attrs.get("colspan") == "16"
            and "empty" in classes
            and parser._text(cells[0]) == "本交易日没有符合正式规则的候选。"
        )
    # Do not discard rows with the wrong number of cells: that would let an
    # injected or truncated business row evade the canonical comparison.
    if len(data_rows) != len(expected):
        return False
    rows: list[list[str]] = []
    for index, row in enumerate(data_rows):
        cells = row.get("cells") or []
        if len(cells) != 16:
            return False
        lane_attr = str((cells[6].get("attrs") or {}).get("data-analysis-lane") or "")
        expected_lane = str(dict(candidates[index]).get("analysis_lane") or "")
        if lane_attr != expected_lane:
            return False
        rows.append([parser._text(cell) for cell in cells])
    return rows == expected


def _csv_candidate_projection(candidate: Mapping[str, Any]) -> list[str]:
    """Return the exact flat/string projection emitted by ``report.py``."""
    flat = _flat_candidate(candidate)
    return [
        "" if flat.get(field) is None else str(flat.get(field))
        for field in REPORT_FIELDS
    ]


def _csv_matches_canonical_candidates(csv_path: Path, candidates: Any) -> bool:
    """Require CSV headers, rows, fields, and order to match canonical JSON."""
    if not isinstance(candidates, list) or any(not isinstance(item, Mapping) for item in candidates):
        return False
    expected = [_csv_candidate_projection(dict(item)) for item in candidates]
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != list(REPORT_FIELDS):
                return False
            rows = list(reader)
    except (OSError, UnicodeError, csv.Error):
        return False
    if any(
        any(key is None or value is None for key, value in row.items())
        for row in rows
    ):
        return False
    if len(rows) != len(expected):
        return False
    actual = [[str(row.get(field, "")) for field in REPORT_FIELDS] for row in rows]
    return actual == expected


def _candidate_has_historical_lane(candidate: Mapping[str, Any]) -> bool:
    """Require the candidate's own canonical historical lane declaration.

    ``approved_lane``/``lane`` are compatibility aliases only; they cannot
    replace ``analysis_lane``.  A historical container is payload data, not a
    lane declaration, and therefore cannot satisfy the publish contract.
    """
    canonical = candidate.get("analysis_lane")
    if canonical != "historical_morphology":
        return False
    for alias in ("approved_lane", "lane"):
        if alias in candidate and candidate.get(alias) != canonical:
            return False
    return True


def _validate_publish_candidate_lanes(candidates: Any) -> None:
    """Fail closed for 2B/2S without an approved historical lane."""
    if not isinstance(candidates, list):
        raise ArtifactValidationError("candidate report candidates must be a list")
    for index, raw in enumerate(candidates):
        if not isinstance(raw, Mapping):
            raise ArtifactValidationError(f"candidate row {index} must be an object")
        code = str(raw.get("bsp_code") or "").strip().upper()
        if code in {"2B", "2S"} and not _candidate_has_historical_lane(raw):
            raise ArtifactValidationError(
                f"candidate row {index} {code} lacks explicit approved historical_morphology lane (2B/2S contract)"
            )


def _validated_report_candidate_lanes(
    report: Mapping[str, Any],
) -> tuple[list[Any], list[Any]]:
    """Validate the two canonical candidate lanes stored in the report JSON."""
    candidates = report.get("candidates")
    if not isinstance(candidates, list):
        raise ArtifactValidationError("candidate report candidates must be a list")
    if any(not isinstance(item, Mapping) for item in candidates):
        raise ArtifactValidationError("candidate report candidates must contain objects")
    sell_signals = report["sell_signals"] if "sell_signals" in report else []
    if not isinstance(sell_signals, list):
        raise ArtifactValidationError("candidate report sell_signals must be a list")
    if any(not isinstance(item, Mapping) for item in sell_signals):
        raise ArtifactValidationError("candidate report sell_signals must contain objects")
    _validate_publish_candidate_lanes(candidates)
    _validate_publish_candidate_lanes(sell_signals)
    return candidates, sell_signals


def _lane_is_current(value: Any) -> bool:
    """Return true only for an explicit current/realtime/causal lane value.

    This deliberately does not inspect arbitrary serialized text.  ``coverage``
    descriptions and ``supported_bsp_codes`` may mention current limitations,
    while a candidate/event is a claim only when its typed lane field says so.
    """
    text = str(value or "").strip().lower().replace("-", "_")
    if not text:
        return False
    tokens = {part for part in text.replace("/", "_").split("_") if part}
    return bool(tokens & {"current", "realtime", "real", "time", "causal", "online"}) and (
        "current" in tokens
        or "realtime" in tokens
        or "causal" in tokens
        or "online" in tokens
        or "real" in tokens and "time" in tokens
    )


def _contains_disabled_causal_claim(
    value: Any,
    path_text: str = "",
    *,
    inherited_lane: bool = False,
    historical_context: bool = False,
) -> list[str]:
    """Find only typed current 2B/2S claims in canonical report fields.

    The previous implementation searched whole JSON/CSV/HTML strings.  That
    made an explanatory ``coverage.limitation`` or a supported-code list look
    like a production claim and also failed to distinguish historical
    morphology from current growth.  We carry lane context through the typed
    event/candidate fields instead.
    """
    findings: list[str] = []
    if isinstance(value, Mapping):
        code = str(value.get("bsp_code") or value.get("code") or "").strip().upper()
        field_lane = any(
            _lane_is_current(value.get(field))
            for field in _CAUSAL_LANE_FIELDS
        )
        # An explicit current/realtime/causal lane is authoritative even when
        # wrapped in a historical-morphology container.  Parent historical
        # keys cannot suppress a typed current 2B/2S claim.
        if code in {"2B", "2S"} and (inherited_lane or field_lane):
            findings.append(path_text or "root")
        for key, nested in value.items():
            key_text = str(key).strip().lower()
            child_path = f"{path_text}.{key}" if path_text else str(key)
            child_historical = historical_context or key_text in _HISTORICAL_KEYS
            child_lane = inherited_lane or key_text in _CAUSAL_LANE_KEYS
            if key_text in _CAUSAL_LANE_FIELDS and _lane_is_current(nested):
                child_lane = True
            if key_text in _POSITIVE_CAUSAL_SCALARS:
                positive = (
                    nested is True
                    or (isinstance(nested, (int, float)) and not isinstance(nested, bool) and nested > 0)
                    or str(nested or "").strip().upper()
                    in {"AVAILABLE", "CONFIRMED", "PUBLISHABLE", "READY"}
                )
                if positive:
                    findings.append(child_path)
            findings.extend(
                _contains_disabled_causal_claim(
                    nested,
                    child_path,
                    inherited_lane=child_lane,
                    historical_context=child_historical,
                )
            )
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for index, nested in enumerate(value):
            findings.extend(
                _contains_disabled_causal_claim(
                    nested,
                    f"{path_text}[{index}]",
                    inherited_lane=inherited_lane,
                    historical_context=historical_context,
                )
            )
    return findings


def _validate_disabled_causal_reports(
    *,
    artifacts: Mapping[str, Mapping[str, Any]],
    coverage: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate every SHA-checked report surface before publication."""
    findings = _contains_disabled_causal_claim(coverage, "child.coverage")
    parsed: dict[str, Any] = {}
    for key in ("json", "summary", "results"):
        path = Path(str(artifacts[key]["path"]))
        try:
            parsed[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ArtifactValidationError(f"{key} report JSON cannot be parsed") from exc
        findings.extend(_contains_disabled_causal_claim(parsed[key], f"{key}"))
    # CSV is a canonical flat projection.  Parse every row and apply the same
    # typed-field rule as JSON; never scan the entire file as an undifferentiated
    # string (``historical_morphology`` and coverage explanations are allowed).
    for key in ("csv", "failures"):
        path = Path(str(artifacts[key]["path"]))
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except (OSError, UnicodeError, csv.Error) as exc:
            raise ArtifactValidationError(f"{key} report cannot be read") from exc
        for index, row in enumerate(rows):
            findings.extend(
                _contains_disabled_causal_claim(
                    dict(row),
                    f"{key}[{index}]",
                )
            )

    # HTML is presentation-only.  Verify that its candidate table is exactly
    # the canonical JSON candidate projection; decisions are never inferred
    # from markup/CSS/deployment paths.
    html_path = Path(str(artifacts["html"]["path"]))
    try:
        html_text = html_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ArtifactValidationError("html report cannot be read") from exc
    canonical_report = parsed["json"]
    if not isinstance(canonical_report, Mapping):
        raise ArtifactValidationError("candidate report JSON root must be an object")
    canonical_candidates, canonical_sell_signals = _validated_report_candidate_lanes(
        canonical_report
    )
    if not _html_matches_canonical_candidates(
        html_text,
        canonical_candidates,
        sell_signals=canonical_sell_signals,
    ):
        findings.append("html")
    # A result can expose current events while candidate selection is empty;
    # that is still a causal claim and must fail closed.
    if findings:
        raise ArtifactValidationError(
            "disabled causal observer report contains current/realtime/causal 2B/2S evidence: "
            + ", ".join(sorted(set(findings))[:20])
        )
    return parsed


_MESSAGE_DIGEST_SCHEMA = "a_share_telegram_semantic_v2"


def _message_limit_from_child(child: Mapping[str, Any] | None) -> int:
    """Read the final child configuration used to build the Telegram text."""
    payload = dict(child or {})
    config = payload.get("config") if isinstance(payload.get("config"), Mapping) else {}
    telegram = config.get("telegram") if isinstance(config.get("telegram"), Mapping) else {}
    candidates = (
        telegram.get("max_items_per_bucket"),
        config.get("max_items_per_bucket"),
        config.get("telegram_max_items_per_bucket"),
        (payload.get("telegram") or {}).get("max_items_per_bucket")
        if isinstance(payload.get("telegram"), Mapping)
        else None,
        payload.get("max_items_per_bucket"),
    )
    for value in candidates:
        if value not in (None, ""):
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                raise ArtifactValidationError("telegram max_items_per_bucket is invalid")
    # The child manifest written by the official entry point always persists
    # this setting.  Keep a compatibility fallback for pre-v2 manifests.
    return 20


def _message_semantic_projection(
    candidate_report: Mapping[str, Any],
    summary_report: Mapping[str, Any],
    *,
    max_items_per_bucket: int,
) -> dict[str, Any]:
    """Project only fields consumed by ``build_telegram_message``.

    Paths, CSS/HTML bytes, timestamps, durations and unrelated diagnostics are
    intentionally absent.  The projection is versioned so a future message
    template can invalidate delivery identity without pretending old records
    are equivalent.
    """
    display_groups = _telegram_candidate_groups(candidate_report.get("candidates") or [])
    summary_data = summary_report.get("summary") if isinstance(summary_report.get("summary"), Mapping) else summary_report
    groups: dict[str, list[dict[str, Any]]] = {}
    group_counts: dict[str, int] = {}
    for side in ("buy", "sell"):
        for bucket in ("confirmed", "watch"):
            group_key = f"{side}:{bucket}"
            zones = [display_groups[f"current_{bucket}_{side}"]]
            if bucket == "confirmed":
                zones.insert(0, display_groups[f"historical_confirmed_{side}"])
            group_counts[f"{side}_{bucket}"] = sum(map(len, zones))
            groups[group_key] = [
                {
                    "symbol": str(item.get("symbol") or ""),
                    "name": str(item.get("name") or ""),
                    "label": _candidate_label(item),
                    "state": str(item.get("candidate_bucket_label") or ("结构确认" if _candidate_bucket(item) == "confirmed" else "尾部观察")),
                    "event_time": str(item.get("event_time") or item.get("anchor_time") or ""),
                    "event_price": str(item.get("event_price") or item.get("anchor_price") or ""),
                    "invalid_price": str((dict(item.get("invalidation")) if isinstance(item.get("invalidation"), Mapping) else {}).get("price") or item.get("invalid_price") or ""),
                    # These immutable historical fields are part of the
                    # notification semantic contract.  Omitting them would
                    # let two reports with different first-observation or
                    # claim-revision provenance share one Telegram identity.
                    "analysis_lane": str(item.get("analysis_lane") or ""),
                    "first_observed_trade_date": str(item.get("first_observed_trade_date") or ""),
                    "historical_claim_revision": str(item.get("historical_claim_revision") or ""),
                }
                for zone in zones for item in zone[:max_items_per_bucket]
            ]
    return {
        "schema_version": _MESSAGE_DIGEST_SCHEMA,
        "candidate_schema": str(candidate_report.get("schema_version") or ""),
        "revision": str(candidate_report.get("bsp_rules_revision") or summary_report.get("bsp_rules_revision") or ""),
        "trade_date": str(candidate_report.get("trade_date") or summary_report.get("trade_date") or ""),
        "counts": {
            "success_count": summary_data.get("success_count", 0),
            "failure_count": summary_data.get("failure_count", 0),
            "candidate_count": sum(group_counts.values()),
            **group_counts,
        },
        "max_items_per_bucket": int(max_items_per_bucket),
        "displayed_candidates": groups,
    }


def _canonical_reports_digest(
    artifacts: Mapping[str, Mapping[str, Any]],
    *,
    child: Mapping[str, Any] | None = None,
    max_items_per_bucket: int | None = None,
    notification_candidates: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    try:
        candidate_report = json.loads(Path(str(artifacts["json"]["path"])).read_text(encoding="utf-8"))
        summary_report = json.loads(Path(str(artifacts["summary"]["path"])).read_text(encoding="utf-8"))
    except (KeyError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactValidationError("canonical reports cannot be read for semantic digest") from exc
    if not isinstance(candidate_report, Mapping) or not isinstance(summary_report, Mapping):
        raise ArtifactValidationError("canonical report roots must be objects")
    if notification_candidates is not None:
        candidate_report = {**candidate_report, "candidates": notification_candidates}
    limit = _message_limit_from_child(child) if max_items_per_bucket is None else max(0, int(max_items_per_bucket))
    basis = _message_semantic_projection(candidate_report, summary_report, max_items_per_bucket=limit)
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _notification_candidates_for_delivery(
    candidates: Sequence[Mapping[str, Any]], *, config_path: Path,
) -> list[Mapping[str, Any]]:
    try:
        ledger_path = _read_config(config_path).get("position_ledger_path")
    except (OSError, ValueError):
        ledger_path = None
    # The supervised scan child also resolves relative paths from REPO_ROOT.
    return recheck_telegram_sell_holdings(candidates, ledger_path, base_dir=REPO_ROOT)


def _message_for_delivery(
    child: Mapping[str, Any],
    *,
    run_dir: Path,
    artifacts: Mapping[str, Mapping[str, Any]] | None = None,
    notification_candidates: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[str, str]:
    """Rebuild Telegram text from validated canonical reports.

    ``latest_message.html`` is intentionally ignored: it is a convenience
    child artifact and cannot be an authority after a process crash or a
    partial rewrite.
    """
    if artifacts is None:
        files = child.get("files")
        if not isinstance(files, Mapping):
            raise ArtifactValidationError("canonical report files missing")
        artifacts = {}
        for key, value in files.items():
            if key not in REQUIRED_REPORT_KEYS:
                continue
            raw_path = value.get("path") if isinstance(value, Mapping) else value
            candidate_path = Path(str(raw_path))
            if not candidate_path.is_absolute():
                candidate_path = run_dir / candidate_path
            artifacts[key] = {"path": str(candidate_path.resolve())}
    try:
        candidate_path = Path(str(artifacts["json"]["path"]))
        summary_path = Path(str(artifacts["summary"]["path"]))
        candidate_report = json.loads(candidate_path.read_text(encoding="utf-8"))
        summary_report = json.loads(summary_path.read_text(encoding="utf-8"))
    except (KeyError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactValidationError("canonical reports cannot rebuild Telegram message") from exc
    if not isinstance(candidate_report, Mapping) or not isinstance(summary_report, Mapping):
        raise ArtifactValidationError("canonical report roots must be objects")
    candidates = candidate_report.get("candidates")
    if not isinstance(candidates, list):
        raise ArtifactValidationError("canonical candidate list is invalid")
    max_items_per_bucket = _message_limit_from_child(child)
    message = build_telegram_message(
        trade_date=str(candidate_report.get("trade_date") or child.get("trade_date") or ""),
        summary=summary_report,
        candidates=candidates if notification_candidates is None else notification_candidates,
        max_items_per_bucket=max_items_per_bucket,
    )
    return message, hashlib.sha256(message.encode("utf-8")).hexdigest()


def _configured_provider_identity(args: argparse.Namespace) -> tuple[str, str]:
    """Resolve the immutable provider trust root before ledger proposal."""

    if bool(getattr(args, "no_send", False)) or not bool(
        getattr(args, "telegram_enabled", True)
    ):
        return NO_SEND_PROVIDER_KEY_ID, NO_SEND_PROVIDER_CHAT_HASH
    config_path = getattr(args, "telegram_config", None)
    try:
        credentials = load_telegram_config(config_path)
        token = credentials.get("bot_token") if isinstance(credentials, Mapping) else None
        chat_id = credentials.get("chat_id") if isinstance(credentials, Mapping) else None
        key = derive_receipt_hmac_key(token)
    except Exception as exc:
        raise LedgerIntegrityError(
            "send-enabled historical ledger proposal cannot resolve Telegram trust root"
        ) from exc
    if chat_id in (None, ""):
        raise LedgerIntegrityError(
            "send-enabled historical ledger proposal requires Telegram target chat"
        )
    return receipt_hmac_key_id(key), hashlib.sha256(str(chat_id).encode("utf-8")).hexdigest()


def _stage_historical_ledger(
    *,
    args: argparse.Namespace,
    child: Mapping[str, Any],
    run_dir: Path,
    coverage: Mapping[str, Any],
    artifacts: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Validate every source/report before proposing an immutable ledger run.

    The proposal is a child artifact, not an authority. In production the
    supervisor rebuilds it from the persisted scan_results and then checks
    the canonical report against all historical identities before the first
    SQLite write. Once ledger.propose succeeds, only the narrow digest/CAS
    transition remains; any exception in that post-propose window is recovered
    immediately as ABANDONED/DELIVERY_UNCERTAIN.
    """

    if not getattr(args, "historical_ledger_enabled", False):
        return None

    provider_key_id, provider_chat_hash = _configured_provider_identity(args)

    payload_meta = child.get("historical_ledger")
    if not isinstance(payload_meta, Mapping):
        raise ArtifactValidationError(
            "historical ledger is enabled but child proposal metadata is missing"
        )
    proposal_path = Path(str(payload_meta.get("proposal_path") or "")).resolve()
    if proposal_path.parent != run_dir.resolve() or proposal_path.name != "historical_ledger_proposal.json":
        raise ArtifactValidationError(
            "historical ledger proposal must be directly under run runtime directory"
        )
    try:
        proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactValidationError("historical ledger proposal cannot be read") from exc
    if not isinstance(proposal, Mapping):
        raise ArtifactValidationError("historical ledger proposal must be an object")

    expected_proposal_sha = str(payload_meta.get("proposal_sha256") or "").strip()
    if not expected_proposal_sha:
        raise LedgerIntegrityError("historical ledger proposal file sha is required")
    actual_proposal_sha = sha256_file(proposal_path)
    if actual_proposal_sha != expected_proposal_sha:
        raise LedgerIntegrityError("historical ledger proposal file sha mismatch")
    if str(proposal.get("schema_version") or "") != "a_share_historical_ledger_v1_proposal":
        raise ArtifactValidationError("historical ledger proposal schema mismatch")
    for field in (
        "schema_version",
        "mode",
        "base_generation",
        "rules_fingerprint",
        "event_count",
        "current_growth_isolated",
        "proposal_digest",
        "digest_schema_version",
        "coverage_digest",
        "causal_observer_capability",
    ):
        if field not in payload_meta:
            raise LedgerIntegrityError(
                f"historical ledger manifest metadata is missing: {field}"
            )
        if str(payload_meta.get(field)) != str(proposal.get(field)):
            raise LedgerIntegrityError(
                f"historical ledger manifest metadata mismatch: {field}"
            )

    trade_date = str(child.get("trade_date") or "").strip()
    run_id = str(child.get("run_id") or "").strip()
    if str(proposal.get("run_id") or "") != run_id:
        raise ArtifactValidationError("historical ledger proposal run identity mismatch")
    if str(proposal.get("trade_date") or "") != trade_date:
        raise ArtifactValidationError("historical ledger proposal trade date mismatch")
    if proposal.get("coverage_passed") is not True or proposal.get("current_growth_isolated") is not True:
        raise LedgerCoverageError("historical ledger proposal coverage/isolation gate failed")
    if not str(proposal.get("coverage_digest") or "").strip():
        raise LedgerIntegrityError("historical ledger proposal coverage digest is required")

    expected_generation = str(getattr(args, "historical_ledger_base_generation", "") or "")
    expected_rules = str(getattr(args, "historical_ledger_rules_fingerprint", "") or "")
    if (
        str(proposal.get("base_generation") or "") != expected_generation
        or str(proposal.get("rules_fingerprint") or "") != expected_rules
    ):
        raise LedgerIntegrityError(
            "historical ledger proposal generation/rules fingerprint mismatch"
        )
    mode = str(proposal.get("mode") or "")
    bootstrap = bool(getattr(args, "historical_ledger_bootstrap", False))
    if bootstrap and mode != "retrospective_bootstrap":
        raise LedgerBootstrapRequired("bootstrap proposal must use retrospective_bootstrap mode")
    if not bootstrap and mode != "production":
        raise LedgerBootstrapRequired("normal production refuses bootstrap-mode historical proposal")

    if not artifacts:
        raise ArtifactValidationError(
            "historical ledger staging requires summary/results/json artifacts"
        )
    try:
        summary_artifact = artifacts.get("summary")
        results_artifact = artifacts.get("results")
        summary_path = Path(
            str(
                summary_artifact.get("path")
                if isinstance(summary_artifact, Mapping)
                else summary_artifact
            )
        )
        results_path = Path(
            str(
                results_artifact.get("path")
                if isinstance(results_artifact, Mapping)
                else results_artifact
            )
        )
        summary_payload = json.loads(summary_path.read_text(encoding="utf-8"))
        results_payload = json.loads(results_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ArtifactValidationError(
            "historical ledger coverage artifacts cannot be read"
        ) from exc
    if not isinstance(summary_payload, Mapping) or not isinstance(results_payload, list):
        raise ArtifactValidationError("historical ledger coverage artifacts are malformed")
    actual_gate = summary_payload.get("coverage_gate")
    if not isinstance(actual_gate, Mapping) or dict(actual_gate) != dict(
        proposal.get("coverage_gate") or {}
    ):
        raise LedgerIntegrityError("historical ledger coverage gate snapshot mismatch")
    actual_coverage = dict(coverage)
    proposal_coverage = dict(proposal.get("coverage_snapshot") or {})
    if actual_coverage != proposal_coverage:
        raise LedgerIntegrityError("historical ledger coverage snapshot mismatch")
    actual_results: list[dict[str, Any]] = []
    for item in results_payload:
        if not isinstance(item, Mapping):
            raise LedgerIntegrityError("historical ledger scan result shape is invalid")
        actual_results.append(dict(item))
    actual_results_digest = "sha256:" + hashlib.sha256(
        _canonical_json(actual_results).encode("utf-8")
    ).hexdigest()
    if actual_results_digest != str(proposal.get("scan_results_digest") or ""):
        raise LedgerIntegrityError("historical ledger scan result digest mismatch")
    actual_coverage_digest = coverage_digest_for_components(
        coverage=actual_coverage,
        coverage_gate=actual_gate,
        publishable=summary_payload.get("publishable") is True,
        scan_results_digest=actual_results_digest,
        current_growth_isolated=True,
    )
    if actual_coverage_digest != str(proposal.get("coverage_digest") or ""):
        raise LedgerIntegrityError("historical ledger coverage digest mismatch")

    rebuilt = build_historical_ledger_payload(
        {
            "coverage": actual_coverage,
            "coverage_gate": dict(actual_gate),
            "publishable": summary_payload.get("publishable") is True,
            "results": actual_results,
        },
        trade_date=trade_date,
        run_id=run_id,
        base_generation=expected_generation,
        rules_fingerprint=expected_rules,
        mode=mode,
        bootstrap=bootstrap,
    )
    if _canonical_json(rebuilt) != _canonical_json(dict(proposal)):
        raise LedgerIntegrityError(
            "historical ledger proposal digest mismatch: rebuilt scan mapping differs"
        )
    validated = validate_ledger_proposal(
        proposal,
        base_generation=expected_generation,
        rules_fingerprint=expected_rules,
        mode=mode,
    )
    expected_digest = str(validated.get("proposal_digest") or "")
    manifest_semantic_digest = str(payload_meta.get("semantic_digest") or "").strip()
    if not manifest_semantic_digest or manifest_semantic_digest != expected_digest:
        raise LedgerIntegrityError("historical ledger semantic digest mismatch")

    raw_events: list[Mapping[str, Any]] = []
    for item in proposal.get("events") or []:
        if not isinstance(item, Mapping) or not isinstance(item.get("raw"), Mapping):
            raise ArtifactValidationError("historical ledger proposal event shape is invalid")
        raw_event = dict(item["raw"])
        validate_historical_observation(
            raw_event,
            trade_date=trade_date,
            market_data_date=str(raw_event.get("market_data_date") or ""),
            strict=True,
        )
        raw_events.append(raw_event)

    ledger_path = Path(
        getattr(args, "historical_ledger_path", args.state_root / "historical_ledger.sqlite")
    ).resolve()
    ledger = HistoricalLedger(ledger_path)

    json_artifact = artifacts.get("json")
    json_path = (
        Path(str(json_artifact.get("path")))
        if isinstance(json_artifact, Mapping)
        else Path(str(json_artifact or ""))
    )
    try:
        candidate_report = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ArtifactValidationError(
            "historical ledger candidate report cannot be read"
        ) from exc
    if not isinstance(candidate_report, Mapping) or not isinstance(
        candidate_report.get("candidates"), list
    ):
        raise ArtifactValidationError("historical ledger candidate report shape is invalid")

    historical_lanes = {
        "historical_morphology",
        "historical",
        "retrospective_bootstrap",
    }
    current_lanes = {
        "current",
        "current_growth",
        "current_realtime",
        "current_prewatch",
        "causal",
        "online",
    }

    def _identity(item: Mapping[str, Any]) -> tuple[str, str]:
        symbol = str(item.get("symbol") or "").strip().upper()
        event_id = str(item.get("event_id") or "").strip()
        if not symbol or not event_id:
            raise LedgerIntegrityError("historical report identity is incomplete")
        return symbol, event_id

    def _raw_map(item: Mapping[str, Any]) -> dict[str, Any]:
        raw = item.get("raw") if isinstance(item.get("raw"), Mapping) else {}
        return dict(raw)

    def _expected_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
        raw = _raw_map(row)

        def _value(name: str, raw_name: str | None = None) -> Any:
            value = row.get(name)
            if value not in (None, ""):
                return value
            return raw.get(raw_name or name, "")

        return {
            "symbol": str(_value("symbol") or "").upper(),
            "event_id": str(_value("event_id") or ""),
            "bsp_code": str(_value("bsp_code") or "").upper(),
            "side": str(_value("side") or "").lower(),
            "bsp_family": str(_value("bsp_family") or "").lower(),
            "event_time": str(_value("event_time") or ""),
            "event_price": str(
                _value("event_price") if _value("event_price") is not None else ""
            ),
            "formal_bsp": True,
            "analysis_lane": str(row.get("analysis_lane") or "").lower(),
            "historical_claim_revision": str(
                row.get("historical_claim_revision") or ""
            ),
            "claim_fingerprint": str(row.get("claim_fingerprint") or ""),
            "historical_rules_fingerprint": str(
                row.get("rules_fingerprint") or expected_rules
            ),
            "event_revision": str(row.get("event_revision") or ""),
            "first_observed_trade_date": str(row.get("first_trade_date") or ""),
            "first_observed_at": str(row.get("first_observed_at") or ""),
            "first_observed_market_data_time": str(
                row.get("first_observed_market_data_time")
                or raw.get("market_data_time")
                or ""
            ),
        }

    all_baseline_rows = ledger.read_events(rules_fingerprint=expected_rules)
    all_existing: dict[tuple[str, str], dict[str, Any]] = {}
    for row in all_baseline_rows:
        lane = str(row.get("analysis_lane") or "").lower()
        if lane not in historical_lanes:
            continue
        key = _identity(row)
        if key in all_existing:
            raise LedgerIntegrityError(f"duplicate historical ledger identity: {key}")
        all_existing[key] = _expected_from_row(row)

    expected_rows: dict[tuple[str, str], dict[str, Any]] = {
        key: row
        for key, row in all_existing.items()
        if row.get("first_observed_trade_date") == trade_date
    }
    frozen_fields = (
        "bsp_code",
        "side",
        "bsp_family",
        "event_time",
        "event_price",
        "analysis_lane",
        "historical_claim_revision",
        "claim_fingerprint",
        "historical_rules_fingerprint",
    )
    for item in proposal.get("events") or []:
        if not isinstance(item, Mapping):
            raise LedgerIntegrityError("historical ledger proposal event shape is invalid")
        raw = _raw_map(item)
        proposal_row = _expected_from_row(
            {
                **dict(item),
                "raw": raw,
                "rules_fingerprint": expected_rules,
                "first_trade_date": raw.get("market_data_date") or raw.get("trade_date"),
                "first_observed_market_data_time": raw.get("market_data_time"),
            }
        )
        key = _identity(proposal_row)
        existing = all_existing.get(key)
        if existing is not None:
            for field in frozen_fields:
                if str(existing.get(field) or "") != str(proposal_row.get(field) or ""):
                    raise LedgerCollisionError(
                        f"proposal/report frozen identity collision: {key}/{field}"
                    )
            if existing.get("first_observed_trade_date") == trade_date:
                expected_rows[key] = existing
            continue
        if str(proposal_row.get("first_observed_trade_date") or "") != trade_date:
            raise LedgerIntegrityError(
                f"new historical identity first observed date mismatch: {key}"
            )
        expected_rows[key] = proposal_row

    report_rows: dict[tuple[str, str], Mapping[str, Any]] = {}
    all_report_identity_keys: set[tuple[str, str]] = set()
    for item in candidate_report.get("candidates") or []:
        if not isinstance(item, Mapping):
            raise LedgerIntegrityError("historical report candidate shape is invalid")
        symbol_text = str(item.get("symbol") or "").strip().upper()
        event_id_text = str(item.get("event_id") or "").strip()
        if symbol_text and event_id_text:
            all_key = (symbol_text, event_id_text)
            if all_key in all_report_identity_keys:
                raise LedgerIntegrityError(f"duplicate report identity: {all_key}")
            all_report_identity_keys.add(all_key)
        lane = str(item.get("analysis_lane") or "").lower()
        if lane in current_lanes and symbol_text and event_id_text:
            if all_key in all_existing:
                raise LedgerCollisionError(
                    f"current candidate overlaps historical identity: {all_key}"
                )
            continue
        if lane not in historical_lanes:
            continue
        observed_date = str(item.get("first_observed_trade_date") or "")
        if observed_date != trade_date:
            raise LedgerIntegrityError(
                "historical report contains an old identity in today's lane"
            )
        key = _identity(item)
        if key in report_rows:
            raise LedgerIntegrityError(f"duplicate historical report identity: {key}")
        report_rows[key] = item

    if set(report_rows) != set(expected_rows):
        raise LedgerIntegrityError(
            "historical report rows do not match ledger baseline/proposal"
        )

    for key, expected in expected_rows.items():
        row = report_rows[key]
        checks = {
            "symbol": expected.get("symbol"),
            "event_id": expected.get("event_id"),
            "bsp_code": expected.get("bsp_code"),
            "side": expected.get("side"),
            "bsp_family": expected.get("bsp_family"),
            "event_time": expected.get("event_time"),
            "event_price": expected.get("event_price"),
            "formal_bsp": expected.get("formal_bsp"),
            "analysis_lane": expected.get("analysis_lane"),
            "historical_claim_revision": expected.get("historical_claim_revision"),
            "claim_fingerprint": expected.get("claim_fingerprint"),
            "historical_rules_fingerprint": expected.get("historical_rules_fingerprint"),
            "event_revision": expected.get("event_revision"),
            "first_observed_trade_date": expected.get("first_observed_trade_date"),
            "first_observed_at": expected.get("first_observed_at"),
            "first_observed_market_data_time": expected.get(
                "first_observed_market_data_time"
            ),
        }
        required_identity_fields = {
            "bsp_code",
            "side",
            "bsp_family",
            "event_time",
            "event_price",
            "analysis_lane",
            "historical_claim_revision",
            "claim_fingerprint",
            "historical_rules_fingerprint",
            "event_revision",
            "first_observed_trade_date",
            "first_observed_market_data_time",
        }
        for field, value in checks.items():
            if field in required_identity_fields and value in (None, ""):
                raise LedgerIntegrityError(
                    f"historical ledger identity field is empty: {key}/{field}"
                )
            if value not in (None, "") and str(row.get(field) or "") != str(value):
                raise LedgerIntegrityError(
                    f"historical report field mismatch: {key}/{field}"
                )

    stage_base = {
        "state": "PREPARED",
        "run_id": run_id,
        "trade_date": trade_date,
        "kind": _DELIVERY_KIND,
        "provider_key_id": provider_key_id,
        "provider_chat_hash": provider_chat_hash,
        "path": str(ledger_path),
        "proposal_path": str(proposal_path),
        "proposal_sha256": expected_proposal_sha,
        "proposal_digest": str(proposal.get("proposal_digest") or ""),
        "semantic_digest": expected_digest,
        "coverage_digest": str(proposal.get("coverage_digest") or ""),
        "event_count": int(proposal.get("event_count") or 0),
        "mode": mode,
        "base_generation": expected_generation,
        "rules_fingerprint": expected_rules,
        "current_growth_isolated": True,
    }
    _atomic_json(run_dir / "historical_ledger_stage.json", stage_base)

    staged: dict[str, Any] | None = None
    try:
        if bootstrap:
            ledger.bootstrap(
                base_generation=expected_generation,
                rules_fingerprint=expected_rules,
                explicit=True,
                no_send=bool(args.no_send),
                mode="retrospective_bootstrap",
            )
        staged = ledger.propose(
            run_id=run_id,
            trade_date=trade_date,
            base_generation=expected_generation,
            rules_fingerprint=expected_rules,
            events=raw_events,
            coverage_passed=True,
            mode=mode,
            bootstrap=bootstrap,
            coverage_digest=str(proposal.get("coverage_digest") or ""),
            causal_observer_capability=str(
                proposal.get("causal_observer_capability") or ""
            ),
            current_growth_isolated=proposal.get("current_growth_isolated") is True,
            digest_schema_version=str(proposal.get("digest_schema_version") or ""),
            provider_key_id=provider_key_id,
            provider_chat_hash=provider_chat_hash,
        )
        if str(staged.get("proposal_digest") or "") != expected_digest:
            raise LedgerIntegrityError("historical ledger staged digest mismatch")
        _atomic_json(
            run_dir / "historical_ledger_stage.json",
            {**stage_base, "state": "PROPOSED"},
        )
    except Exception as exc:
        row = ledger.run(run_id)
        recovery: dict[str, Any] = {
            "run_id": run_id,
            "state": "POST_PROPOSE_FAILURE",
            "reason": str(exc),
            "stage": stage_base,
        }
        if row is not None and str(row.get("terminal_status") or "").upper() == "PROPOSED":
            try:
                recovery["transition"] = ledger.abandon(
                    run_id, reason=f"post-propose stage failure: {type(exc).__name__}"
                )
                recovery["state"] = "ABANDONED"
            except HistoricalLedgerError as abandon_exc:
                try:
                    recovery["transition"] = ledger.mark_delivery_uncertain(
                        run_id,
                        reason=f"post-propose cleanup failed: {type(abandon_exc).__name__}",
                    )
                    recovery["state"] = "DELIVERY_UNCERTAIN"
                except HistoricalLedgerError as uncertain_exc:
                    recovery["cleanup_error"] = type(uncertain_exc).__name__
                    recovery["state"] = "DELIVERY_UNCERTAIN"
        _atomic_json(run_dir / "historical_ledger_recovery.json", recovery)
        raise

    result_stage = {**stage_base, "state": "PROPOSED"}
    return result_stage


def _delivery_plan(
    *,
    trade_date: str,
    run_id: str,
    message: str,
    report_sha256: str,
    chat_hash: str,
    kind: str,
    canonical_reports_digest: str,
) -> tuple[list[str], list[dict[str, Any]]]:
    chunks = chunk_message(message)
    keys: list[str] = []
    refs: list[dict[str, Any]] = []
    for index, chunk in enumerate(chunks):
        key = stable_delivery_key(
            trade_date=trade_date,
            run_id=run_id,
            chunk_index=index,
            chunk_text=chunk,
            report_sha256=report_sha256,
            chat_hash=chat_hash,
            kind=kind,
            canonical_reports_digest=canonical_reports_digest,
        )
        keys.append(key)
        refs.append(
            {
                "delivery_key": key,
                "chunk_index": index,
                "chunk_sha256": hashlib.sha256(chunk.encode("utf-8")).hexdigest(),
                "expected_plaintext_sha256": hashlib.sha256(
                    telegram_html_to_plaintext(chunk).encode("utf-8")
                ).hexdigest(),
            }
        )
    return keys, refs


def _persist_delivery_outcome(
    run_dir: Path,
    delivery: Mapping[str, Any],
    *,
    state: str,
) -> None:
    payload = {
        "schema_version": _DELIVERY_OUTCOME_SCHEMA,
        "state": str(state).upper(),
        "run_id": str(delivery.get("run_id") or ""),
        "trade_date": str(delivery.get("trade_date") or ""),
        "updated_at": iso_now(),
        "delivery": dict(delivery),
    }
    _atomic_json(run_dir / "telegram_delivery_outcome.json", payload)
    persisted = _read_json_mapping(run_dir / "telegram_delivery_outcome.json")
    if (
        not isinstance(persisted, Mapping)
        or str(persisted.get("run_id") or "") != str(payload["run_id"])
        or str(persisted.get("trade_date") or "") != str(payload["trade_date"])
        or not isinstance(persisted.get("delivery"), Mapping)
    ):
        raise RuntimeError("telegram delivery outcome read-back mismatch")


def _delivery_uncertain_summary(
    *,
    trade_date: str,
    run_id: str,
    report_sha256: str,
    canonical_reports_digest: str,
    chat_hash: str,
    chunk_count: int,
    receipt_keys: Sequence[str],
    receipt_chunks: Sequence[Mapping[str, Any]],
    reason: str,
    provider_key_id: str = "",
    provider_chat_hash: str = "",
) -> dict[str, Any]:
    return {
        "enabled": True,
        "chunk_count": int(chunk_count),
        "states": [DeliveryState.UNCERTAIN.value],
        "sent": False,
        "uncertain": True,
        "delivery_status": "DELIVERY_UNCERTAIN",
        "canonical_reports_digest": str(canonical_reports_digest),
        "trade_date": str(trade_date),
        "run_id": str(run_id),
        "kind": _DELIVERY_KIND,
        "provider_key_id": str(provider_key_id),
        "provider_chat_hash": str(provider_chat_hash),
        "report_sha256": str(report_sha256),
        "message_sha256": str(report_sha256),
        "chat_hash": str(chat_hash),
        "receipt_keys": [str(item) for item in receipt_keys],
        "receipt_chunks": [dict(item) for item in receipt_chunks],
        "reason": str(reason),
    }


def _deliver_telegram(
    *,
    args: argparse.Namespace,
    trade_date: str,
    run_id: str,
    run_dir: Path,
    child: Mapping[str, Any] | None = None,
    message: str,
    report_sha256: str,
    artifacts: Mapping[str, Mapping[str, Any]],
    notification_candidates: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    canonical_reports_digest = _canonical_reports_digest(
        artifacts, child=child, notification_candidates=notification_candidates,
    )
    if args.no_send or not getattr(args, "telegram_enabled", True):
        summary = {
            "enabled": False,
            "reason": "no_send" if args.no_send else "disabled_by_production_config",
            "trade_date": str(trade_date),
            "run_id": str(run_id),
            "kind": _DELIVERY_KIND,
            "provider_key_id": NO_SEND_PROVIDER_KEY_ID,
            "provider_chat_hash": NO_SEND_PROVIDER_CHAT_HASH,
            "report_sha256": str(report_sha256),
            "message_sha256": str(report_sha256),
            "canonical_reports_digest": str(canonical_reports_digest),
            "chunk_count": 0,
            "states": [],
            "sent": False,
            "uncertain": False,
            "delivery_status": "NOT_SENT",
            "receipt_keys": [],
            "receipt_chunks": [],
        }
        try:
            _persist_delivery_outcome(run_dir, summary, state="NOT_SENT")
        except Exception as exc:
            # No outbound request occurred, but an absent outcome sidecar is
            # still unsafe for later recovery because runtime config could
            # have changed before the next invocation.
            summary = {
                **summary,
                "uncertain": True,
                "delivery_status": "DELIVERY_UNCERTAIN",
                "reason": f"delivery outcome persist failed: {type(exc).__name__}",
            }
        return summary

    credentials = load_telegram_config(args.telegram_config)
    client = TelegramClient(bot_token=credentials["bot_token"], chat_id=credentials["chat_id"])
    receipt_hmac_key = derive_receipt_hmac_key(credentials["bot_token"])
    receipt_key_id = receipt_hmac_key_id(receipt_hmac_key)
    store = TelegramDelivery(getattr(args, "telegram_state_path", args.state_root / "telegram_delivery.json"))
    chat_hash = hashlib.sha256(str(credentials["chat_id"]).encode("utf-8")).hexdigest()
    receipt_keys, receipt_chunks = _delivery_plan(
        trade_date=trade_date,
        run_id=run_id,
        message=message,
        report_sha256=report_sha256,
        chat_hash=chat_hash,
        kind=_DELIVERY_KIND,
        canonical_reports_digest=canonical_reports_digest,
    )
    intent = {
        "enabled": True,
        "trade_date": str(trade_date),
        "run_id": str(run_id),
        "kind": _DELIVERY_KIND,
        "report_sha256": str(report_sha256),
        "message_sha256": str(report_sha256),
        "chat_hash": str(chat_hash),
        "provider_key_id": receipt_key_id,
        "provider_chat_hash": str(chat_hash),
        "canonical_reports_digest": str(canonical_reports_digest),
        "chunk_count": len(receipt_keys),
        "receipt_keys": receipt_keys,
        "receipt_chunks": receipt_chunks,
        "delivery_status": "PREPARED",
        "states": [DeliveryState.PREPARED.value],
        "sent": False,
        "uncertain": False,
    }
    try:
        _persist_delivery_outcome(run_dir, intent, state="PREPARED")
    except Exception as exc:
        return _delivery_uncertain_summary(
            trade_date=trade_date,
            run_id=run_id,
            report_sha256=report_sha256,
            canonical_reports_digest=canonical_reports_digest,
            chat_hash=chat_hash,
            chunk_count=len(receipt_keys),
            receipt_keys=receipt_keys,
            receipt_chunks=receipt_chunks,
            reason=f"delivery intent persist failed: {type(exc).__name__}",
        )
    try:
        records = store.deliver(
            trade_date=trade_date,
            run_id=run_id,
            message=message,
            report_sha256=report_sha256,
            send=client.send_message,
            chat_hash=chat_hash,
            kind=_DELIVERY_KIND,
            canonical_reports_digest=canonical_reports_digest,
            target_chat_id=credentials["chat_id"],
            provider_hmac_key=receipt_hmac_key,
            provider_key_id=receipt_key_id,
        )
    except DeliveryUncertain as exc:
        summary = _delivery_uncertain_summary(
            trade_date=trade_date,
            run_id=run_id,
            report_sha256=report_sha256,
            canonical_reports_digest=canonical_reports_digest,
            chat_hash=chat_hash,
            chunk_count=len(receipt_keys),
            receipt_keys=receipt_keys,
            receipt_chunks=receipt_chunks,
            reason=type(exc).__name__,
            provider_key_id=receipt_key_id,
            provider_chat_hash=chat_hash,
        )
        try:
            _persist_delivery_outcome(run_dir, summary, state="UNCERTAIN")
        except Exception:
            pass
        return summary
    states = {str(record.get("state") or "").upper() for record in records}
    returned_keys = [str(record.get("delivery_key") or "").strip() for record in records if str(record.get("delivery_key") or "").strip()]
    adopted_keys = [
        str(record.get("delivery_key") or "").strip()
        for record in records
        if str(record.get("adopted_from_run_id") or "").strip()
        and str(record.get("delivery_key") or "").strip()
    ]
    summary = {
        **intent,
        "states": sorted(states),
        "sent": len(records) == len(receipt_keys) and states == {DeliveryState.SENT.value},
        "uncertain": bool(states.intersection({DeliveryState.UNCERTAIN.value, DeliveryState.IN_FLIGHT.value})) or len(records) != len(receipt_keys),
        "delivery_status": "SENT" if len(records) == len(receipt_keys) and states == {DeliveryState.SENT.value} else "DELIVERY_UNCERTAIN",
        "receipt_keys": returned_keys,
        "adopted_receipt_keys": adopted_keys,
    }
    if summary["uncertain"]:
        summary["reason"] = "incomplete or unresolved Telegram receipt set"
    try:
        _persist_delivery_outcome(run_dir, summary, state=str(summary["delivery_status"]))
    except Exception as exc:
        summary = {
            **summary,
            "uncertain": True,
            "sent": False,
            "delivery_status": "DELIVERY_UNCERTAIN",
            "reason": f"delivery outcome persist failed: {type(exc).__name__}",
        }
    return summary


def _terminal_manifest(
    args: argparse.Namespace,
    *,
    trade_date: str,
    reason: str,
    status: str = "FAILED_PREFLIGHT",
    error_type: str = "",
    blocker_refs: Sequence[str] | None = None,
    termination_summary_record: bool = False,
) -> Path:
    safe_date = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(trade_date)) or "unknown"
    root = Path(args.runtime_root).resolve() / safe_date / f"supervisor-failure-{uuid.uuid4().hex[:12]}"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "manifest.json"
    payload = {
        "schema_version": "a_share_production_run_manifest_v3",
        "run_id": root.name,
        "trade_date": str(trade_date),
        "status": status,
        "ok": False,
        "started_at": iso_now(),
        "finished_at": iso_now(),
        "reason": reason,
    }
    if getattr(args, "validation_scope", None) is not None:
        payload["validation_scope"] = dict(args.validation_scope)
    if str(status or "").upper() == "TERMINATION_UNCONFIRMED":
        # A resolution is deliberately absent until a later locked audit has
        # verified the original child identity dead.
        payload["resolution"] = None
    if termination_summary_record:
        # This manifest summarizes other termination blockers and has no child
        # identity of its own.  It must never become an independent auditor
        # blocker; the original source manifests remain authoritative.
        payload["termination_summary_record"] = True
        payload["blocker_refs"] = sorted(
            {
                str(ref)
                for ref in (blocker_refs or ())
                if str(ref).strip()
            }
        )
    if error_type:
        payload["error_type"] = error_type
    cached = getattr(args, "_cache_preflight_cache", None)
    if isinstance(cached, tuple) and len(cached) == 3 and isinstance(cached[0], Mapping):
        # Bind the exact health object already held in memory.  The terminal
        # failure path must not re-open cache files merely to explain why the
        # preflight failed.
        cache_preflight_path = root / "cache_preflight.json"
        health = dict(cached[0])
        health.setdefault("schema_version", "a_share_daily_cache_health_v1")
        health.setdefault("passed", False)
        _atomic_json(cache_preflight_path, health)
        payload["cache_preflight"] = str(cache_preflight_path.resolve())
        payload["cache_preflight_sha256"] = sha256_file(cache_preflight_path)
    _atomic_json(path, payload)
    return path


def run_supervised(args: argparse.Namespace) -> int:
    _lock_v43_environment()
    try:
        _apply_local_overlay(args)
    except ProcessTerminationUnconfirmed as exc:
        path = _terminal_manifest(
            args,
            trade_date=str(args.trade_date or "unknown"),
            reason="TERMINATION_UNCONFIRMED",
            status="TERMINATION_UNCONFIRMED",
            error_type=type(exc).__name__,
        )
        print(json.dumps({"ok": False, "reason": "TERMINATION_UNCONFIRMED", "manifest": str(path)}, ensure_ascii=False))
        return 2
    except Exception as exc:
        path = _terminal_manifest(args, trade_date=str(args.trade_date or "unknown"), reason="FAILED_PREFLIGHT", error_type=type(exc).__name__)
        print(json.dumps({"ok": False, "reason": str(exc), "manifest": str(path)}, ensure_ascii=False))
        return 2
    # Resolve before any date-derived path is created.  The default is the
    # latest explicit OPEN day whose regular session has closed; an explicit
    # current-day request before 15:00 Asia/Shanghai is rejected.
    current_now = _as_shanghai(now_shanghai())
    raw_trade_date = str(args.trade_date or current_now.date().isoformat()).strip()
    try:
        trade_date = _resolve_trade_date(args, now=current_now)
    except CalendarDataError as exc:
        path = _terminal_manifest(
            args,
            trade_date=raw_trade_date,
            reason="FAILED_PREFLIGHT",
            error_type=type(exc).__name__,
        )
        print(json.dumps({"ok": False, "reason": str(exc), "manifest": str(path)}, ensure_ascii=False))
        return 2

    lock_path = args.state_root / "a_share_daily_scan.lock"
    try:
        # The lock is acquired before calendar evaluation and cross-day
        # recovery, so two Task Scheduler invocations cannot race recovery or
        # write terminal manifests concurrently.
        with RunLock(lock_path):
            try:
                # Repair transactions share this exact production lock and
                # state-root journal. Recover an interrupted swap before
                # reading any cache bytes; otherwise preflight could observe
                # a mixed active/quarantine view.
                repair_journal_path = args.state_root / "a_share_kline_repair.journal.json"
                if repair_journal_path.is_file():
                    from a_share.repair_kline_cache import recover_repair_journal  # noqa: WPS433

                    repair_journal = json.loads(repair_journal_path.read_text(encoding="utf-8"))
                    if not isinstance(repair_journal, Mapping):
                        raise RuntimeError("repair journal is not an object")
                    repair_status = str(repair_journal.get("status") or "").upper()
                    if repair_status != "COMMITTED":
                        recover_repair_journal(
                            repair_journal_path,
                            lock_path=lock_path,
                            lock_held=True,
                        )
                # Cache-only validation is deliberately first.  A corrupt or
                # incomplete cache must not construct/open the historical
                # ledger, run recovery, create WAL state, or abandon a prior
                # proposal.
                _cache_health, _cache_inventory, cache_checks = _cache_only_preflight(args)
                cache_failures = [name for name, passed in cache_checks.items() if not passed]
                if cache_failures:
                    raise RuntimeError("cache preflight failed: " + ", ".join(cache_failures))
                # Delivery/ledger recovery must run while the original stage
                # sidecar is still authoritative.  Generic abandoned-run
                # recovery is deliberately second: it must never erase a
                # COMPLETING window before strict SENT receipts are checked.
                ledger_abandoned = _recover_historical_ledger_failures(args)
                ledger_recovered = _recover_historical_ledger_successes(args)
                recovered = RunManifestStore.recover_abandoned(args.runtime_root, stale_after_seconds=30 * 60, immediate_dead_owner=True)
                termination_review = RunManifestStore.resolve_unconfirmed_terminations(args.runtime_root)
                # A terminal SUCCEEDED manifest is the historical ledger
                # recovery authority.  Commit its staged proposal before
                # advertising the run through latest_success.json; otherwise
                # a crash window can expose a canonical report while history
                # is still PROPOSED.
                promoted_pending = (
                    []
                    if getattr(args, "scoped_delivery_validation", False)
                    else _promote_succeeded_pending(args.runtime_root)
                )
                # Recovery may have advanced the CAS generation.  Resolve it
                # only now, under the same RunLock that serializes commits.
                _refresh_historical_ledger_generation(args)
            except ProcessTerminationUnconfirmed as exc:
                path = _terminal_manifest(
                    args,
                    trade_date=trade_date,
                    reason="TERMINATION_UNCONFIRMED",
                    status="TERMINATION_UNCONFIRMED",
                    error_type=type(exc).__name__,
                )
                print(json.dumps({"ok": False, "reason": "TERMINATION_UNCONFIRMED", "manifest": str(path)}, ensure_ascii=False))
                return 2
            except Exception as exc:
                path = _terminal_manifest(args, trade_date=trade_date, reason="FAILED_PREFLIGHT", error_type=type(exc).__name__)
                print(json.dumps({"ok": False, "reason": str(exc), "manifest": str(path)}, ensure_ascii=False))
                return 2
            def _termination_resolution_proven(item: Mapping[str, Any]) -> bool:
                """Accept an auditor result only with both death proofs.

                The supervisor must remain fail-closed even if an older or
                injected auditor result reports ``resolved=True`` without
                independently verified owner and child identities.
                """
                return bool(
                    item.get("resolved")
                    and item.get("verified_dead") is True
                    and item.get("owner_identity_state") == PROCESS_IDENTITY_VERIFIED_DEAD
                    and item.get("child_identity_state") == PROCESS_IDENTITY_VERIFIED_DEAD
                )

            resolved_paths = {
                str(item.get("path") or "")
                for item in termination_review
                if _termination_resolution_proven(item)
            }
            resolved_run_ids = {
                str(item.get("run_id") or "")
                for item in termination_review
                if _termination_resolution_proven(item)
            }
            unconfirmed = [
                item for item in recovered
                if (
                    str(item.get("status") or "").upper() == "TERMINATION_UNCONFIRMED"
                    or bool(dict(item.get("recovery") or {}).get("termination_unconfirmed"))
                )
                and str(item.get("path") or "") not in resolved_paths
                and str(item.get("run_id") or "") not in resolved_run_ids
            ]
            unconfirmed.extend(
                item
                for item in termination_review
                if not _termination_resolution_proven(item)
            )
            if unconfirmed:
                # Never start a replacement child while an old PID/tree could
                # still be alive.  Persist a non-blocking summary that points
                # at the original source manifests.  A childless
                # TERMINATION_UNCONFIRMED record here would be interpreted by
                # the global termination auditor as a second independent
                # blocker and could poison recovery forever.
                blocker_refs = sorted(
                    {
                        str(item.get("path") or "")
                        for item in unconfirmed
                        if str(item.get("path") or "").strip()
                    }
                )
                path = _terminal_manifest(
                    args,
                    trade_date=trade_date,
                    reason="TERMINATION_UNCONFIRMED",
                    status="FAILED_PREFLIGHT",
                    error_type="ProcessTerminationUnconfirmed",
                    blocker_refs=blocker_refs,
                    termination_summary_record=True,
                )
                print(json.dumps({"ok": False, "reason": "TERMINATION_UNCONFIRMED", "manifest": str(path)}, ensure_ascii=False))
                return 2
            try:
                calendar = TradingCalendar(args.calendar)
                status = calendar.status(trade_date)
            except CalendarDataError as exc:
                path = _terminal_manifest(args, trade_date=trade_date, reason="FAILED_PREFLIGHT", error_type=type(exc).__name__)
                print(json.dumps({"ok": False, "reason": str(exc), "manifest": str(path)}, ensure_ascii=False))
                return 2
            date_root = (args.runtime_root / trade_date).resolve()
            date_root.mkdir(parents=True, exist_ok=True)
            if status != "OPEN":
                run_id = f"skip-{trade_date}-{uuid.uuid4().hex[:8]}"
                run_dir = date_root / run_id
                store = RunManifestStore(run_dir / "manifest.json", run_id=run_id)
                skip_payload = {
                    "schema_version": "a_share_production_run_manifest_v3",
                    "run_id": run_id,
                    "trade_date": trade_date,
                    "status": "SKIPPED" if status == "CLOSED" else "FAILED",
                    "ok": status == "CLOSED",
                    "started_at": iso_now(),
                    "finished_at": iso_now(),
                    "calendar_status": status,
                    "recovered_count": len(recovered),
                    "promoted_pending_count": len(promoted_pending),
                    "historical_ledger_recovered_count": len(ledger_recovered),
                    "historical_ledger_abandoned_count": len(ledger_abandoned),
                    "reason": "calendar_closed" if status == "CLOSED" else "calendar_unknown_fail_closed",
                }
                if getattr(args, "validation_scope", None) is not None:
                    skip_payload["validation_scope"] = dict(args.validation_scope)
                store.write(skip_payload)
                print(json.dumps({"ok": status == "CLOSED", "status": "SKIPPED" if status == "CLOSED" else "FAILED", "trade_date": trade_date, "calendar_status": status, "manifest": str(run_dir / "manifest.json")}, ensure_ascii=False))
                return 0 if status == "CLOSED" else 2
            return _run_open_day(args, trade_date=trade_date, date_root=date_root)
    except ProcessTerminationUnconfirmed as exc:
        path = _terminal_manifest(
            args,
            trade_date=trade_date,
            reason="TERMINATION_UNCONFIRMED",
            status="TERMINATION_UNCONFIRMED",
            error_type=type(exc).__name__,
        )
        print(json.dumps({"ok": False, "reason": "TERMINATION_UNCONFIRMED", "manifest": str(path)}, ensure_ascii=False))
        return 2
    except LockHeldError as exc:
        # Structured lock conflicts are safe to consume by Task Scheduler
        # logging/retry logic and never expose secrets.
        payload = exc.to_dict()
        print(json.dumps({"ok": False, "status": "LOCK_HELD", "lock": payload}, ensure_ascii=False))
        return 3


def _run_open_day(args: argparse.Namespace, *, trade_date: str, date_root: Path) -> int:
    _lock_v43_environment()
    run_id = _run_id(trade_date)
    run_dir = date_root / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = RunManifestStore(run_dir / "manifest.json", run_id=run_id)
    try:
        try:
            cache_preflight_path = run_dir / "cache_preflight.json"
            preflight = _preflight(
                args,
                require_telegram=not args.no_send,
                cache_preflight_path=cache_preflight_path,
            )
            cache_preflight_record = {
                "path": str(cache_preflight_path.resolve()),
                "sha256": sha256_file(cache_preflight_path),
            }
            preflight["cache_preflight"] = dict(cache_preflight_record)
            run_revision, run_revision_record = _capture_supervisor_run_revision(
                config_path=args.config,
                run_dir=run_dir,
                preflight=preflight,
            )
        except Exception as exc:
            # The cache-only preflight may fail before its normal success
            # writer (for example while opening the universe CSV).  Persist a
            # structured in-memory failure object now, before finalizing the
            # terminal manifest, so the manifest always binds a real sidecar
            # path and SHA without re-reading cache files.
            if not cache_preflight_path.is_file():
                cached = getattr(args, "_cache_preflight_cache", None)
                cached_health = cached[0] if isinstance(cached, tuple) and cached and isinstance(cached[0], Mapping) else None
                fallback_health = dict(cached_health or {})
                fallback_health.setdefault("schema_version", "a_share_daily_cache_health_v1")
                fallback_health["passed"] = False
                fallback_health.setdefault("cache_root", str(getattr(args, "cache_root", "")))
                fallback_health["failure"] = {"type": type(exc).__name__, "reason": str(exc)}
                _atomic_json(cache_preflight_path, fallback_health)
            manifest.start(
                trade_date=trade_date,
                run_id=run_id,
                calendar_status="OPEN",
                runtime_dir=str(run_dir),
                started_at=iso_now(),
                **(
                    {"validation_scope": dict(args.validation_scope)}
                    if getattr(args, "validation_scope", None) is not None
                    else {}
                ),
            )
            manifest.finalize(
                ok=False,
                status="FAILED_PREFLIGHT",
                reason=str(exc),
                error_type=type(exc).__name__,
                cache_preflight=str(run_dir / "cache_preflight.json"),
                cache_preflight_sha256=(
                    sha256_file(run_dir / "cache_preflight.json")
                    if (run_dir / "cache_preflight.json").is_file()
                    else ""
                ),
            )
            print(json.dumps({"ok": False, "run_id": run_id, "reason": str(exc), "status": "FAILED_PREFLIGHT"}, ensure_ascii=False))
            return 2
        manifest.start(
            trade_date=trade_date,
            run_id=run_id,
            calendar_status="OPEN",
            preflight=preflight,
            cache_preflight=dict(preflight.get("cache_preflight") or {}),
            run_revision=dict(run_revision_record),
            runtime_dir=str(run_dir),
            started_at=iso_now(),
            **(
                {"validation_scope": dict(args.validation_scope)}
                if getattr(args, "validation_scope", None) is not None
                else {}
            ),
        )
        progress = run_dir / "progress.json"
        stdout_path = run_dir / "child.stdout.log"
        stderr_path = run_dir / "child.stderr.log"
        scan_expected_stock_count = getattr(args, "scan_expected_stock_count", None)
        if scan_expected_stock_count is None:
            scan_expected_stock_count = getattr(args, "expected_stock_count", 0)
        child_argv = [
            sys.executable,
            str(args.child_script),
            "--config", str(args.config),
            "--universe-csv", str(args.universe_csv),
            "--trade-date", trade_date,
            "--run-id", run_id,
            "--runtime-dir", str(run_dir),
            "--progress-path", str(progress),
            "--cache-root", str(args.cache_root),
            "--rust-bin", str(args.rust_bin),
            "--base-level", str(getattr(args, "cache_base_level", "5M") or "5M"),
            "--expected-stock-count", str(int(scan_expected_stock_count or 0)),
            "--strict-production-gate",
            "--output-dir", str((args.output_root / trade_date / run_id).resolve()),
            "--run-revision-evidence", str(run_revision_record["path"]),
            "--no-send",
        ]
        if getattr(args, "scoped_delivery_validation", False):
            child_argv += [
                "--scoped-delivery-validation",
                "--production-expected-stock-count",
                str(int(getattr(args, "production_expected_stock_count", 5018))),
            ]
        if getattr(args, "historical_ledger_bootstrap", False):
            child_argv += ["--historical-ledger-bootstrap"]
        if getattr(args, "historical_ledger_enabled", False) and not getattr(
            args, "scoped_delivery_validation", False
        ):
            child_argv += [
                "--historical-ledger-enabled",
                "--historical-ledger-path",
                str(Path(getattr(args, "historical_ledger_path")).resolve()),
                "--historical-ledger-base-generation",
                str(getattr(args, "historical_ledger_base_generation", "")),
                "--historical-ledger-rules-fingerprint",
                str(getattr(args, "historical_ledger_rules_fingerprint", "")),
            ]
        if getattr(args, "test_mode", False):
            child_argv += ["--test-mode"]
        if args.limit is not None:
            child_argv += ["--limit", str(int(args.limit))]
        if args.offset:
            child_argv += ["--offset", str(int(args.offset))]
        if args.no_refresh:
            child_argv += ["--no-refresh"]
        try:
            _validate_parent_run_revision(
                run_revision_record,
                run_revision,
                config_path=args.config,
            )
        except RunRevisionMismatch as exc:
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="run_revision_gate_failed",
                error_type=type(exc).__name__,
                error=str(exc),
            )
            return 2
        try:
            with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
                last_heartbeat = [0.0]
                def heartbeat() -> None:
                    now_monotonic = __import__("time").monotonic()
                    if now_monotonic - last_heartbeat[0] < max(1.0, float(args.heartbeat_seconds)):
                        return
                    last_heartbeat[0] = now_monotonic
                    payload = {"heartbeat_at": iso_now(), "progress_path": str(progress)}
                    try:
                        if progress.is_file():
                            payload["progress"] = json.loads(progress.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        payload["progress_read_error"] = True
                    try:
                        manifest.heartbeat(**payload)
                    except Exception as exc:
                        raise RuntimeError("heartbeat_write_failed") from exc

                code, timed_out = run_process_with_timeout(
                    child_argv,
                    timeout_seconds=float(args.timeout_seconds),
                    cwd=REPO_ROOT,
                    stdout=stdout,
                    stderr=stderr,
                    heartbeat=heartbeat,
                    # Poll frequently for timeout accuracy, but heartbeat writes
                    # are throttled inside the callback to the configured 30s.
                    poll_seconds=1.0,
                    on_started=lambda pid: manifest.transition(
                        "STARTED",
                        child_pid=int(pid),
                        child_identity=process_identity(int(pid)),
                    ),
                )
        except ProcessTerminationUnconfirmed as exc:
            manifest.finalize(
                ok=False,
                status="TERMINATION_UNCONFIRMED",
                reason="TERMINATION_UNCONFIRMED",
                error_type=type(exc).__name__,
            )
            print(
                json.dumps(
                    {
                        "ok": False,
                        "run_id": run_id,
                        "reason": "TERMINATION_UNCONFIRMED",
                        "status": "TERMINATION_UNCONFIRMED",
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        if timed_out:
            manifest.finalize(ok=False, status="FAILED", reason="child_timeout", timed_out=True, child_exit_code=code)
            return 1
        child_path = run_dir / "child_manifest.json"
        if code != 0 or not child_path.is_file():
            coverage_failure = (
                code != 0
                and (run_dir / "child_error.json").is_file()
                and (run_dir / "blocked_scan_diagnostics.json").is_file()
            )
            reason = "child_nonzero_exit" if code != 0 else "child_manifest_missing"
            terminal_status = "FAILED"
            binding: dict[str, Any] = {}
            if coverage_failure:
                try:
                    child_error_payload = json.loads((run_dir / "child_error.json").read_text(encoding="utf-8"))
                    blocked_payload = json.loads((run_dir / "blocked_scan_diagnostics.json").read_text(encoding="utf-8"))
                    if isinstance(child_error_payload, Mapping):
                        binding["child_error"] = dict(child_error_payload)
                    if isinstance(blocked_payload, Mapping):
                        binding["blocked_diagnostics"] = dict(blocked_payload)
                    binding["terminal_artifacts"] = {
                        "child_error_path": str((run_dir / "child_error.json").resolve()),
                        "child_error_sha256": sha256_file(run_dir / "child_error.json"),
                        "blocked_diagnostics_path": str((run_dir / "blocked_scan_diagnostics.json").resolve()),
                        "blocked_diagnostics_sha256": sha256_file(run_dir / "blocked_scan_diagnostics.json"),
                    }
                except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise RuntimeError("coverage failure artifacts are not parseable") from exc
            manifest.finalize(ok=False, status=terminal_status, reason=reason, child_exit_code=code, **binding)
            return 1
        child = json.loads(child_path.read_text(encoding="utf-8"))
        if not isinstance(child, Mapping):
            manifest.finalize(ok=False, status="FAILED", reason="child_manifest_invalid", child_exit_code=code)
            return 1
        identity_missing = [key for key in ("run_id", "trade_date", "runtime_dir") if not str(child.get(key) or "").strip()]
        if identity_missing:
            manifest.finalize(ok=False, status="FAILED", reason="child_identity_missing", missing_identity_fields=identity_missing, child_exit_code=code)
            return 2
        if str(child.get("run_id")) != run_id or str(child.get("trade_date")) != trade_date:
            manifest.finalize(ok=False, status="FAILED", reason="child_identity_mismatch", child_exit_code=code)
            return 2
        if Path(str(child.get("runtime_dir"))).resolve() != run_dir.resolve():
            manifest.finalize(ok=False, status="FAILED", reason="child_runtime_dir_mismatch", child_exit_code=code)
            return 2
        child_schema = str(child.get("schema_version") or "")
        if child_schema not in {"a_share_production_run_manifest_v3", "a_share_daily_run_manifest_v2"}:
            manifest.finalize(ok=False, status="FAILED", reason="child_manifest_schema_unsupported", child_exit_code=code)
            return 1
        try:
            _validate_parent_run_revision(
                run_revision_record,
                run_revision,
                config_path=args.config,
            )
            worker_revision_validation = _validate_child_run_revision(child, run_revision)
        except RunRevisionMismatch as exc:
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="run_revision_gate_failed",
                error_type=type(exc).__name__,
                error=str(exc),
                child_exit_code=code,
            )
            return 2
        manifest_state = manifest.read() or {}
        manifest.transition(
            str(manifest_state.get("status") or "STARTED"),
            run_revision=dict(run_revision_record),
            worker_revision_validation=worker_revision_validation,
        )
        if getattr(args, "scoped_delivery_validation", False):
            try:
                _validate_scoped_child_validation_scope(child, args)
            except ArtifactValidationError as exc:
                manifest.finalize(
                    ok=False,
                    status="FAILED",
                    reason="scoped_validation_scope_mismatch",
                    error_type=type(exc).__name__,
                    error=str(exc),
                    child_exit_code=code,
                )
                return 2
        if child.get("ok") is not True:
            manifest.finalize(ok=False, status="FAILED", reason="child_publish_gate_failed", child_exit_code=code)
            return 1
        output_dir = (args.output_root / trade_date / run_id).resolve()
        try:
            artifacts = _validate_reports(
                child,
                run_dir=run_dir,
                trade_date=trade_date,
                run_id=run_id,
                output_dir=output_dir,
            )
        except ArtifactValidationError as exc:
            failure_reason = (
                "causal_current_2b_2s_claim"
                if "2B/2S" in str(exc)
                else "canonical_report_contract_failed"
            )
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason=failure_reason,
                error_type=type(exc).__name__,
                child_exit_code=code,
            )
            return 2
        coverage_raw = child.get("coverage") if isinstance(child, Mapping) else {}
        coverage = dict(coverage_raw) if isinstance(coverage_raw, Mapping) else {}
        # Older child manifests omitted the explicit disabled-observer fields.
        # Fill only the safe, fail-closed defaults; a positive/current value is
        # never invented by this compatibility path.
        for key, value in _DEFAULT_DISABLED_CAUSAL_COVERAGE.items():
            coverage.setdefault(key, value)
        try:
            outbox_count = int(coverage.get("causal_online_outbox_count") or 0)
        except (TypeError, ValueError):
            outbox_count = -1
        causal_exact_disabled = (
            str(coverage.get("causal_observer_capability") or "") == "disabled"
            and coverage.get("causal_observer_ready") is False
            and coverage.get("current_second_class_publishable") is False
            and outbox_count == 0
        )
        if not causal_exact_disabled:
            manifest.finalize(ok=False, status="FAILED", reason="causal_capability_contract_violation", child_exit_code=code, coverage=dict(coverage))
            return 2
        causal_gate = daily_snapshot_causal_gate(coverage)
        try:
            report_payloads = _validate_disabled_causal_reports(
                artifacts=artifacts,
                coverage=coverage,
            )
            # Read candidates only from the SHA-validated daily_candidates.json;
            # child-manifest annotations are not an authoritative report input.
            candidate_report = report_payloads["json"]
        except (KeyError, OSError, UnicodeError, json.JSONDecodeError, ArtifactValidationError) as exc:
            failure_reason = (
                "causal_current_2b_2s_claim"
                if "2B/2S" in str(exc)
                else "causal_report_contract_failed"
            )
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason=failure_reason,
                error_type=type(exc).__name__,
                child_exit_code=code,
            )
            return 2
        candidates = candidate_report.get("candidates") if isinstance(candidate_report, Mapping) else None
        if not isinstance(candidates, list):
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="candidate_report_candidates_invalid",
                child_exit_code=code,
            )
            return 2
        # A disabled production causal observer must not publish any 2B/2S
        # candidate.  Historical morphology is intentionally a separate lane
        # and should never have entered this publishable candidate list.
        current_claim = bool(
            coverage.get("current_second_class_publishable") is True
            or coverage.get("causal_observer_ready") is True
            or str(child.get("current_2b_2s_status") or "").upper() in {"CONFIRMED", "PUBLISHABLE", "AVAILABLE"}
        )
        if current_claim:
            manifest.finalize(ok=False, status="FAILED", reason="causal_current_2b_2s_claim", child_exit_code=code, causal_gate=causal_gate)
            return 2
        try:
            ledger_stage = _stage_historical_ledger(
                args=args,
                child=child,
                run_dir=run_dir,
                coverage=coverage,
                artifacts=artifacts,
            )
        except (ArtifactValidationError, HistoricalLedgerError) as exc:
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="historical_ledger_gate_failed",
                error_type=type(exc).__name__,
                child_exit_code=code,
                causal_gate=causal_gate,
            )
            return 2
        # Persist the staged proposal before any later report/message/delivery
        # step can fail.  A deterministic failure after staging must leave a
        # durable manifest reference so the next locked supervisor can call
        # ``abandon`` explicitly; otherwise the SQLite PROPOSED row would be
        # indistinguishable from an orphan and a same-generation retry would
        # remain blocked forever.
        manifest.transition(
            "REPORT_PUBLISHED",
            child_exit_code=code,
            child_manifest=str(child_path),
            artifacts=artifacts,
            causal_gate=causal_gate,
            historical_ledger=ledger_stage,
        )
        notification_candidates = None
        if not args.no_send and getattr(args, "telegram_enabled", True):
            notification_candidates = _notification_candidates_for_delivery(
                candidates, config_path=args.config,
            )
        message, message_sha = _message_for_delivery(
            child, run_dir=run_dir, artifacts=artifacts,
            notification_candidates=notification_candidates,
        )
        if getattr(args, "scoped_delivery_validation", False):
            scope = dict(getattr(args, "validation_scope", {}) or {})
            message = (
                "<b>⚠️ SCOPED DELIVERY VALIDATION "
                f"({scope.get('limit', '?')}/{scope.get('production_expected_stock_count', '?')})</b>\n"
                + message
            )
            message_sha = hashlib.sha256(message.encode("utf-8")).hexdigest()
        message_lower = message.lower()
        if any(code in message.upper() for code in ("2B", "2S")) and any(
            token in message_lower for token in ("current", "realtime", "real_time", "causal", "online")
        ):
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="causal_current_2b_2s_claim",
                child_exit_code=code,
                historical_ledger=ledger_stage,
                delivery=delivery if "delivery" in locals() else None,
            )
            return 2
        try:
            _validate_parent_run_revision(
                run_revision_record,
                run_revision,
                config_path=args.config,
            )
        except RunRevisionMismatch as exc:
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="run_revision_gate_failed",
                error_type=type(exc).__name__,
                error=str(exc),
                child_exit_code=code,
                historical_ledger=ledger_stage,
            )
            return 2
        manifest.transition(
            "COMPLETING",
            message_sha256=message_sha,
            historical_ledger=ledger_stage,
        )
        delivery = _deliver_telegram(
            args=args,
            trade_date=trade_date,
            run_id=run_id,
            run_dir=run_dir,
            child=child,
            message=message,
            report_sha256=message_sha,
            artifacts=artifacts,
            notification_candidates=notification_candidates,
        )
        # The Telegram store has already recorded per-chunk transitions, but
        # the supervisor must also persist the complete outcome/reference set
        # before touching a pointer or terminal manifest.  This closes the
        # crash-after-SENT window even when the caller supplied a custom
        # delivery implementation in tests or maintenance tooling.
        try:
            _persist_delivery_outcome(
                run_dir,
                delivery,
                state=str(delivery.get("delivery_status") or "DELIVERY_UNCERTAIN"),
            )
        except Exception as exc:
            delivery = {
                **dict(delivery),
                "uncertain": True,
                "sent": False,
                "delivery_status": "DELIVERY_UNCERTAIN",
                "reason": f"delivery outcome persist failed: {type(exc).__name__}",
            }
        if delivery.get("uncertain"):
            if ledger_stage is not None:
                try:
                    HistoricalLedger(
                        Path(
                            getattr(
                                args,
                                "historical_ledger_path",
                                args.state_root / "historical_ledger.sqlite",
                            )
                        )
                    ).mark_delivery_uncertain(
                        run_id=run_id,
                        reason="telegram delivery outcome is ambiguous",
                    )
                except HistoricalLedgerError as exc:
                    manifest.finalize(
                        ok=False,
                        status="FAILED",
                        reason="historical_ledger_uncertain_transition_failed",
                        error_type=type(exc).__name__,
                        child_exit_code=code,
                        child_manifest=str(child_path),
                        artifacts=artifacts,
                        causal_gate=causal_gate,
                        delivery=delivery,
                        historical_ledger=ledger_stage,
                    )
                    return 2
            final = manifest.finalize(
                ok=False,
                status="DELIVERY_UNCERTAIN",
                reason="telegram_delivery_uncertain",
                child_exit_code=code,
                child_manifest=str(child_path),
                artifacts=artifacts,
                causal_gate=causal_gate,
                delivery=delivery,
                historical_ledger=ledger_stage,
            )
            print(json.dumps(final, ensure_ascii=False, indent=2))
            # An ambiguous Telegram outcome is terminal until an operator
            # reconciles the durable delivery state.  Return success to Task
            # Scheduler so its generic RestartOnFailure policy cannot issue a
            # duplicate send; scan failures remain non-zero and retryable.
            return 0
        if getattr(args, "scoped_delivery_validation", False):
            final = manifest.finalize(
                ok=True,
                status="SUCCEEDED",
                child_exit_code=code,
                child_manifest=str(child_path),
                artifacts=artifacts,
                causal_gate=causal_gate,
                delivery=delivery,
                validation_scope=dict(getattr(args, "validation_scope", {}) or {}),
                publish_phase="SCOPED_DELIVERY_VALIDATION",
                latest_success_skipped=True,
                historical_ledger_commit_skipped=True,
                # Explicitly communicate that current 2B/2S are not claimed.
                current_2b_2s_status="BLOCKED_CAUSAL_CAPABILITY_DISABLED",
            )
            print(json.dumps(final, ensure_ascii=False, indent=2))
            return 0
        canonical_pointer_path = args.runtime_root / "latest_success.json"
        pending_pointer_path = _pending_success_pointer_path(args.runtime_root, run_id)
        pending_pointer = {
            "schema_version": "a_share_latest_success_v1",
            "trade_date": trade_date,
            "run_id": run_id,
            "manifest": str(run_dir / "manifest.json"),
            "artifacts": artifacts,
            "causal_gate": causal_gate,
            "manifest_status": "COMPLETING",
            "publish_phase": "PENDING_PREPARED",
            "updated_at": iso_now(),
        }
        try:
            _atomic_json(pending_pointer_path, pending_pointer)
            persisted_pointer = json.loads(pending_pointer_path.read_text(encoding="utf-8"))
            if (
                not isinstance(persisted_pointer, Mapping)
                or persisted_pointer.get("run_id") != run_id
                or persisted_pointer.get("trade_date") != trade_date
                or persisted_pointer.get("manifest_status") != "COMPLETING"
            ):
                raise RuntimeError("pending success pointer read-back mismatch")
        except Exception as exc:
            manifest.finalize(
                ok=False,
                status="FAILED",
                reason="latest_pointer_write_failed",
                error_type=type(exc).__name__,
                child_exit_code=code,
                child_manifest=str(child_path),
                artifacts=artifacts,
                causal_gate=causal_gate,
                delivery=delivery,
                historical_ledger=ledger_stage,
            )
            print(json.dumps({"ok": False, "run_id": run_id, "reason": "latest_pointer_write_failed"}, ensure_ascii=False))
            return 2
        # The terminal manifest is the sole success authority.  Only after it
        # is durable may the advisory pointer advertise SUCCEEDED.
        final = manifest.finalize(
            ok=True,
            status="SUCCEEDED",
            child_exit_code=code,
            child_manifest=str(child_path),
            artifacts=artifacts,
            causal_gate=causal_gate,
            delivery=delivery,
            pointer=str(canonical_pointer_path),
            pending_pointer=str(pending_pointer_path),
            # Explicitly communicate that current 2B/2S are not claimed.
            current_2b_2s_status="BLOCKED_CAUSAL_CAPABILITY_DISABLED",
            historical_ledger=ledger_stage,
        )
        if ledger_stage is not None:
            try:
                committed_ledger = HistoricalLedger(
                    Path(getattr(args, "historical_ledger_path", args.state_root / "historical_ledger.sqlite"))
                ).commit(
                    run_id=run_id,
                    terminal_status="SUCCEEDED",
                    delivery_state=str(delivery.get("delivery_status") or ("NOT_SENT" if args.no_send else "SENT")),
                    coverage_passed=True,
                )
                ledger_stage = {**ledger_stage, "state": "COMMITTED", "commit": committed_ledger}
                # The terminal manifest is immutable by design.  Persist the
                # commit receipt in a sidecar for recovery/audit; the child
                # and canonical report remain unchanged.
                _atomic_json(run_dir / "historical_ledger_commit.json", ledger_stage)
            except HistoricalLedgerError as exc:
                # SUCCEEDED is already durable per the protocol.  Leave the
                # proposal in SQLite so the next locked supervisor can retry
                # the idempotent commit rather than silently losing history.
                _atomic_json(
                    run_dir / "historical_ledger_commit_pending.json",
                    {**ledger_stage, "state": "COMMIT_PENDING", "reason": str(exc)},
                )
                print(json.dumps({"ok": False, "run_id": run_id, "reason": "historical_ledger_commit_pending"}, ensure_ascii=False))
                return 2
        try:
            pending_succeeded = dict(pending_pointer)
            pending_succeeded["manifest_status"] = "SUCCEEDED"
            pending_succeeded["publish_phase"] = "READY_TO_PROMOTE"
            pending_succeeded["updated_at"] = iso_now()
            _atomic_json(pending_pointer_path, pending_succeeded)
            persisted_ready = json.loads(pending_pointer_path.read_text(encoding="utf-8"))
            if not isinstance(persisted_ready, Mapping) or persisted_ready.get("manifest_status") != "SUCCEEDED":
                raise RuntimeError("pending success pointer SUCCEEDED read-back mismatch")
        except Exception as exc:
            # The SUCCEEDED manifest is immutable and recovery can promote a
            # COMPLETING pointer whose manifest is already terminal.
            print(
                json.dumps(
                    {"ok": False, "run_id": run_id, "reason": "latest_pointer_write_pending", "error_type": type(exc).__name__},
                    ensure_ascii=False,
                )
            )
            return 2
        try:
            _promote_pending_success_pointer(
                pending_pointer_path,
                canonical_path=canonical_pointer_path,
            )
        except Exception as exc:
            # The terminal manifest is intentionally immutable.  The pending
            # SUCCEEDED pointer remains for the next locked supervisor start
            # to promote; canonical latest_success.json is not overwritten.
            print(
                json.dumps(
                    {
                        "ok": False,
                        "run_id": run_id,
                        "reason": "latest_pointer_promotion_pending",
                        "error_type": type(exc).__name__,
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        print(json.dumps(final, ensure_ascii=False, indent=2))
        return 0
    except ProcessTerminationUnconfirmed as exc:
        try:
            current = manifest.read() or {}
            if str(current.get("status") or "").upper() != "TERMINATION_UNCONFIRMED":
                manifest.finalize(
                    ok=False,
                    status="TERMINATION_UNCONFIRMED",
                    reason="TERMINATION_UNCONFIRMED",
                    error_type=type(exc).__name__,
                )
        except Exception:
            pass
        print(
            json.dumps(
                {
                    "ok": False,
                    "run_id": run_id,
                    "reason": "TERMINATION_UNCONFIRMED",
                    "status": "TERMINATION_UNCONFIRMED",
                },
                ensure_ascii=False,
            )
        )
        return 2
    except Exception as exc:
        try:
            current = manifest.read() or {}
            if str(current.get("status") or "").upper() not in {"SUCCEEDED", "FAILED", "FAILED_PREFLIGHT", "FAILED_COVERAGE", "DELIVERY_UNCERTAIN", "ABANDONED", "SKIPPED", "TERMINATION_UNCONFIRMED"}:
                finalize_kwargs: dict[str, Any] = {}
                if isinstance(current.get("historical_ledger"), Mapping):
                    finalize_kwargs["historical_ledger"] = current["historical_ledger"]
                else:
                    stage_sidecar = run_dir / "historical_ledger_stage.json"
                    try:
                        sidecar = json.loads(stage_sidecar.read_text(encoding="utf-8"))
                    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
                        sidecar = None
                    if isinstance(sidecar, Mapping) and str(sidecar.get("state") or "").upper() in {"PROPOSED", "COMMIT_PENDING"}:
                        finalize_kwargs["historical_ledger"] = dict(sidecar)
                if isinstance(current.get("delivery"), Mapping):
                    finalize_kwargs["delivery"] = current["delivery"]
                manifest.finalize(
                    ok=False,
                    status="FAILED",
                    reason="supervisor_exception",
                    error_type=type(exc).__name__,
                    error=str(exc),
                    **finalize_kwargs,
                )
            else:
                manifest.mark_abandoned(reason="supervisor_exception", error_type=type(exc).__name__, error=str(exc))
        except Exception:
            pass
        print(json.dumps({"ok": False, "run_id": run_id, "reason": str(exc)}, ensure_ascii=False))
        return 1


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return run_supervised(args)
    except CalendarDataError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 2
