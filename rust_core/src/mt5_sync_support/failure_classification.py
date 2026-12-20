"""Deterministic failure taxonomy shared by worker, cycle and scheduler."""
from __future__ import annotations

import re
from typing import Any, Mapping

RECOVERABLE_INITIALIZATION = "recoverable_initialization"
TRANSIENT_BROKER_OR_IO = "transient_broker_or_io"
MT5_LINK_UNAVAILABLE = "mt5_link_unavailable"
TIMEOUT_OR_BUDGET = "timeout_or_budget"
DETERMINISTIC_CONTRACT = "deterministic_contract"
CORRUPT_FORMAL_STATE = "corrupt_formal_state"
CONFIGURATION = "configuration"
RUNTIME_SOURCE_DRIFT = "runtime_source_drift"
MARKET_FRONTIER_BLOCKED = "market_frontier_blocked"
UNKNOWN = "unknown"

FAILURE_CLASS_PRIORITY = (
    RUNTIME_SOURCE_DRIFT,
    CONFIGURATION,
    CORRUPT_FORMAL_STATE,
    DETERMINISTIC_CONTRACT,
    TIMEOUT_OR_BUDGET,
    RECOVERABLE_INITIALIZATION,
    TRANSIENT_BROKER_OR_IO,
    MT5_LINK_UNAVAILABLE,
    UNKNOWN,
    MARKET_FRONTIER_BLOCKED,
)

_CORRUPT_MARKERS = (
    "pending_only_publication_receipt_invalid",
    "pending_only_latest_checkpoint_file_binding_invalid",
    "pending_only_latest_checkpoint_state_binding_invalid",
    "pending_only_full_checkpoint_sha_binding_invalid",
    "pending_only_full_checkpoint_manifest_binding_invalid",
    "rule_change_rebaseline_input_does_not_cover_latest_history",
    "rule_change_rebaseline_changed_verified_checkpoint_required",
    "rule_change_archive_",
    "frozen formal baseline",
)
_RECOVERABLE_MARKERS = (
    "pending_common_window_requires_l2_anchor",
    "recoverable_initialization",
    "cache_only_no_formal",
)
_TIMEOUT_MARKERS = (
    "timed out",
    "timeout",
    "deadline exceeded",
    "budget exhausted",
    "search_incomplete",
)
_TRANSIENT_MARKERS = (
    "winerror 32",
    "winerror 33",
    "sharing violation",
    "file in use",
    "temporarily unavailable",
    "terminal call failed",
    "broker bootstrap pipe failed",
    "mt5brokertimeout",
    "mt5brokerstalegeneration",
    "broker fetch deadline",
)
_BROKER_TRANSIENT_MARKERS = (
    "mt5brokertimeout",
    "mt5brokerterminalcallfailed",
    "mt5brokerstalegeneration",
    "broker fetch deadline",
    "broker request deadline",
    "broker chunk deadline",
)
_CONFIG_MARKERS = (
    "configuration aliases",
    "invalid symbol/base configuration",
    "config ",
    "jsondecodeerror",
    "unsupported mt5 base level",
    "requires mt5_broker_enabled=true",
)

_SOURCE_DRIFT_PREFIXES = (
    "sidepath source revision does not match launcher preflight:",
    "sidepath source changed during authoritative build:",
)

_PENDING_ONLY_FRONTIER_PATTERN = re.compile(
    r"^pending_only_stitch_validation_failed:l[0-3]:"
    r"no_internal_residual:\{.*\}$",
    re.DOTALL,
)
_SIDEPATH_FRONTIER_PATTERN = re.compile(
    r"^sidepath contract validation failed: l[0-3]: v26 tail window unresolved: "
    r"scope_unresolved: no_hard_clean_structural_completion_path_in_source_closure; "
    r"quality gate structural validation failed; "
    r"quality gate contains severe anomalies"
    r"(?:; diagnostic: [^;]+)?$",
)


def _is_market_frontier_blocked(message: str, exception_name: str) -> bool:
    if _PENDING_ONLY_FRONTIER_PATTERN.fullmatch(message):
        return True
    return bool(
        exception_name == "sidepathcontractfailure"
        and _SIDEPATH_FRONTIER_PATTERN.fullmatch(message)
    )


def classify_failure(
    error: object,
    *,
    exception_type: str = "",
    explicit_class: str = "",
    timed_out: bool = False,
    configuration_failure: bool = False,
) -> str:
    """Classify without replacing the original error text or traceback."""
    explicit = str(explicit_class or "").strip()
    exception_name = str(exception_type or "").strip().lower()
    message = str(error).strip().lower()
    if explicit == RUNTIME_SOURCE_DRIFT or message.startswith(_SOURCE_DRIFT_PREFIXES):
        return RUNTIME_SOURCE_DRIFT
    text = f"{exception_name} {message}".strip()
    # A boot failure occurs before any symbol is dispatched. The periodic
    # owner can then back off once for the entire terminal, never per job.
    if (explicit in {"", UNKNOWN} and not configuration_failure
            and message.startswith("minute broker startup failed:")
            and ("mt5 initialize failed: (-6," in message or "mt5_link_disconnected" in message)):
        return MT5_LINK_UNAVAILABLE
    # An MT5 broker transport timeout is retryable I/O.  It must win over the
    # generic word "timeout" and over a stale timeout_or_budget label.  Search
    # execution budgets remain TIMEOUT_OR_BUDGET because their exception type
    # is RuntimeBudgetIncomplete, not an MT5 broker exception.
    if any(marker in exception_name or marker in text for marker in _BROKER_TRANSIENT_MARKERS):
        return TRANSIENT_BROKER_OR_IO
    if explicit == MARKET_FRONTIER_BLOCKED or (
        explicit in {"", UNKNOWN, DETERMINISTIC_CONTRACT}
        and not timed_out
        and not configuration_failure
        and _is_market_frontier_blocked(message, exception_name)
    ):
        return MARKET_FRONTIER_BLOCKED
    if explicit in FAILURE_CLASS_PRIORITY:
        return explicit
    if timed_out:
        return TIMEOUT_OR_BUDGET
    if configuration_failure:
        return CONFIGURATION
    if any(marker in text for marker in _CORRUPT_MARKERS):
        return CORRUPT_FORMAL_STATE
    if any(marker in text for marker in _RECOVERABLE_MARKERS):
        return RECOVERABLE_INITIALIZATION
    if any(marker in text for marker in _TIMEOUT_MARKERS):
        return TIMEOUT_OR_BUDGET
    if any(marker in text for marker in _CONFIG_MARKERS):
        return CONFIGURATION
    if any(marker in text for marker in _TRANSIENT_MARKERS):
        return TRANSIENT_BROKER_OR_IO
    if explicit == DETERMINISTIC_CONTRACT or "deterministic_contract" in text:
        return DETERMINISTIC_CONTRACT
    return UNKNOWN


def classify_failure_row(row: Mapping[str, Any]) -> str:
    return classify_failure(
        row.get("error") or row.get("reason") or "",
        exception_type=str(row.get("exception_type") or ""),
        explicit_class=str(row.get("failure_class") or ""),
        timed_out=bool(row.get("timed_out")),
        configuration_failure=bool(row.get("configuration_failure")),
    )


def exception_failure_details(exc: BaseException) -> dict[str, Any]:
    """Preserve structured recovery hints without losing the traceback."""
    details: dict[str, Any] = {}
    for name in (
        "search_status", "checkpoint_path", "checkpoint_identity",
        "checkpoint_completed_work_count", "resume_cursor", "stage", "reason",
    ):
        value = getattr(exc, name, None)
        if value not in (None, ""):
            details[name] = value
    if hasattr(exc, "resumable"):
        details["resumable"] = bool(getattr(exc, "resumable"))
    return details


def cycle_failure_class(rows: list[Mapping[str, Any]]) -> str:
    observed = {
        classify_failure_row(row)
        for row in rows
        if row.get("status") not in {"ok", "waiting"} and row.get("ok") is not True
    }
    for value in FAILURE_CLASS_PRIORITY:
        if value in observed:
            return value
    return ""


def retry_policy(failure_class: str) -> dict[str, Any]:
    value = str(failure_class or UNKNOWN)
    if value == TRANSIENT_BROKER_OR_IO:
        return {"retry": True, "max_attempts": 3, "backoff_multiplier": 2.0}
    return {"retry": False, "max_attempts": 0, "backoff_multiplier": 1.0}
