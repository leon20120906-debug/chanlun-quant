from __future__ import annotations

"""Append-only historical BSP event ledger.

The daily scanner produces a retrospective snapshot.  This module is the
durable boundary for that snapshot: current-growth events and the causal
first-class anchor ledger are deliberately not accepted here.  A run is first
*proposed* and can only be committed after the supervisor has validated every
report and reached terminal ``SUCCEEDED`` with an unambiguous delivery state.

The database is intentionally small and local (SQLite WAL/FULL).  Historical
event rows are immutable; raw revisions are appended as observations while
the first observation and its claim identity remain frozen.
"""

import hashlib
import hmac
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .telegram_delivery import (
    canonical_receipt_envelope,
    receipt_hmac_key_id,
    verify_receipt_signature,
)


SCHEMA_VERSION = "a_share_historical_ledger_v1"
PROPOSAL_DIGEST_SCHEMA_VERSION = "a_share_historical_ledger_digest_v2"
# Public aliases used by the production plan.  Keep the short names above for
# backwards compatibility with the first child/supervisor integration, while
# exposing an explicit claim-revision namespace for future schema epochs.
HISTORICAL_LEDGER_SCHEMA_VERSION = SCHEMA_VERSION
HISTORICAL_CLAIM_REVISION = "historical-claim-v1"
LEDGER_MODE = "retrospective_bootstrap"
DEFAULT_DELIVERY_KIND = "a_share_daily_report"
# Explicit no-send domain.  A send-enabled run must persist a real
# token-derived provider key id and target chat hash before proposal; callers
# may not leave either trust-root field blank.
NO_SEND_PROVIDER_KEY_ID = "NONE"
NO_SEND_PROVIDER_CHAT_HASH = "NONE"
_TERMINAL_SUCCESS = "SUCCEEDED"
_UNCERTAIN_DELIVERY = {"UNCERTAIN", "DELIVERY_UNCERTAIN", "IN_FLIGHT"}
_UNKNOWN_EPOCH_VALUES = {
    "",
    "unknown",
    "unknown-bsp-rules",
    "unknown-sidepath-revision",
    "none",
    "null",
}
_EVENT_LANES = {"historical_morphology", "historical", "retrospective_bootstrap"}
_CURRENT_LANES = {
    "current",
    "current_growth",
    "current_realtime",
    "current_prewatch",
    "causal",
    "online",
}
SUPPORTED_BSP_CODES = {"1B", "2B", "3B", "1S", "2S", "3S"}


class HistoricalLedgerError(RuntimeError):
    """Base class for fail-closed ledger errors."""


class HistoricalRuleMismatch(HistoricalLedgerError):
    """The proposal belongs to a different immutable rules epoch."""


class LedgerBootstrapRequired(HistoricalLedgerError):
    pass


class LedgerGenerationMismatch(HistoricalLedgerError):
    pass


class LedgerCoverageError(HistoricalLedgerError):
    pass


class LedgerTerminalStateError(HistoricalLedgerError):
    pass


class LedgerCollisionError(HistoricalLedgerError):
    pass


class LedgerIntegrityError(HistoricalLedgerError):
    pass


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _late_delivery_proof_body(proof: Mapping[str, Any]) -> dict[str, Any]:
    """Return the exact outer proof body covered by its HMAC."""

    return {
        str(key): value
        for key, value in proof.items()
        if str(key) not in {"proof_signature", "proof_key_id", "proof_digest"}
    }


def sign_late_delivery_proof(proof: Mapping[str, Any], key: Any) -> str:
    """Sign a structured provider proof with the runtime Telegram key."""

    if not isinstance(proof, Mapping):
        raise LedgerIntegrityError("late delivery proof must be a mapping")
    if not isinstance(key, (bytes, bytearray, memoryview)) or not bytes(key):
        raise LedgerIntegrityError("late delivery proof HMAC key is unavailable")
    return hmac.new(
        bytes(key),
        _canonical(_late_delivery_proof_body(proof)).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def coverage_digest_for_scan(
    *,
    coverage: Mapping[str, Any],
    coverage_gate: Mapping[str, Any],
    publishable: bool,
    results: Sequence[Mapping[str, Any]],
    current_growth_isolated: bool,
) -> str:
    """Hash the complete scan coverage/result semantic payload."""

    return _sha(
        {
            "coverage": dict(coverage),
            "coverage_gate": dict(coverage_gate),
            "publishable": bool(publishable),
            "results": [dict(item) for item in results],
            "current_growth_isolated": bool(current_growth_isolated),
        }
    )


def coverage_digest_for_components(
    *,
    coverage: Mapping[str, Any],
    coverage_gate: Mapping[str, Any],
    publishable: bool,
    scan_results_digest: str,
    current_growth_isolated: bool,
) -> str:
    return _sha(
        {
            "coverage": dict(coverage),
            "coverage_gate": dict(coverage_gate),
            "publishable": bool(publishable),
            "scan_results_digest": str(scan_results_digest),
            "current_growth_isolated": bool(current_growth_isolated),
        }
    )


def _proposal_digest(
    *,
    run_id: str,
    trade_date: str,
    base_generation: str,
    rules_fingerprint: str,
    events: Iterable[Mapping[str, Any]],
    coverage_digest: str = "",
    coverage_passed: bool = True,
    current_growth_isolated: bool = True,
    causal_observer_capability: str = "",
    event_count: int | None = None,
    digest_schema_version: str = PROPOSAL_DIGEST_SCHEMA_VERSION,
) -> str:
    """Canonical digest shared by builder, SQLite staging and supervisor.

    Lane and claim revision are part of the digest.  The first-observation
    fields are included when available so an otherwise identical row cannot
    be replayed with a different historical date or observation mode.
    """

    projected: list[dict[str, Any]] = []
    for event in events:
        raw = event.get("raw") if isinstance(event.get("raw"), Mapping) else event
        raw_map = dict(raw) if isinstance(raw, Mapping) else {}
        projected.append(
            {
                "identity": (
                    str(event.get("rules_fingerprint") or rules_fingerprint),
                    str(event.get("symbol") or raw_map.get("symbol") or "").strip().upper(),
                    str(event.get("event_id") or raw_map.get("event_id") or "").strip(),
                ),
                "event_revision": str(
                    event.get("event_revision") or raw_map.get("event_revision") or ""
                ),
                "historical_claim_revision": str(
                    event.get("historical_claim_revision")
                    or historical_claim_revision(raw_map)
                ),
                "analysis_lane": str(
                    event.get("analysis_lane") or raw_map.get("analysis_lane") or ""
                ).strip().lower(),
                "claim_fingerprint": str(
                    event.get("claim_fingerprint") or _sha(_claim_payload(raw_map))
                ),
                # ``claim`` is intentionally carried in proposal events as a
                # frozen, auditable projection.  It is redundant with
                # ``raw`` by design, so the proposal validator below requires
                # strict equality; including it in the digest prevents a
                # caller from changing only the redundant field unnoticed.
                "claim": (
                    dict(event.get("claim"))
                    if isinstance(event.get("claim"), Mapping)
                    else _claim_payload(raw_map)
                ),
                "first_observed_trade_date": str(
                    event.get("first_observed_trade_date")
                    or raw_map.get("first_observed_trade_date")
                    or raw_map.get("trade_date")
                    or ""
                ),
                "first_observed_at": str(
                    event.get("first_observed_at")
                    or raw_map.get("first_observed_at")
                    or ""
                ),
                "first_observed_market_data_time": str(
                    event.get("first_observed_market_data_time")
                    or raw_map.get("first_observed_market_data_time")
                    or raw_map.get("market_data_time")
                    or ""
                ),
                "observation_mode": str(
                    event.get("observation_mode")
                    or raw_map.get("observation_mode")
                    or "production"
                ).strip().lower(),
            }
        )
    projected.sort(key=lambda item: _canonical(item))
    if event_count is None:
        event_count = len(projected)
    return _sha(
        {
            "digest_schema_version": str(digest_schema_version),
            "run_id": str(run_id),
            "trade_date": str(trade_date),
            "base_generation": str(base_generation),
            "rules_fingerprint": str(rules_fingerprint),
            "coverage_digest": str(coverage_digest),
            "coverage_passed": bool(coverage_passed),
            "current_growth_isolated": bool(current_growth_isolated),
            "causal_observer_capability": str(causal_observer_capability),
            "event_count": int(event_count),
            "events": projected,
        }
    )


def _new_generation(base_generation: str, run_id: str, proposal_digest: str) -> str:
    """Create a non-reusable CAS token for a committed run."""

    # Include a random nonce even when a process retries the same run.  The
    # committed_runs UNIQUE constraint is the final collision guard inside the
    # transaction; callers must never derive a generation from the trade date.
    nonce = uuid.uuid4().hex
    return "gen-" + hashlib.sha256(
        _canonical(
            {
                "base_generation": str(base_generation),
                "run_id": str(run_id),
                "proposal_digest": str(proposal_digest),
                "nonce": nonce,
            }
        ).encode("utf-8")
    ).hexdigest()


def _rule_epoch_semantic_digest(epoch: Mapping[str, Any]) -> str:
    """Hash the immutable rule-epoch components stored in SQLite.

    The fingerprint itself is supplied by the production caller, but the
    components that justify it are persisted as well.  Keeping a separate
    semantic digest lets preflight detect an operator editing one component
    (or replacing it with an ``unknown`` placeholder) without silently
    accepting the original fingerprint.
    """

    return _sha(
        {
            "rules_fingerprint": str(epoch.get("rules_fingerprint") or ""),
            "bsp_rules_revision": str(epoch.get("bsp_rules_revision") or ""),
            "sidepath_algorithm_revision": str(
                epoch.get("sidepath_algorithm_revision") or ""
            ),
            "official_engine": str(epoch.get("official_engine") or ""),
            "historical_claim_revision": str(
                epoch.get("historical_claim_revision") or ""
            ),
            "base_level": str(epoch.get("base_level") or ""),
        }
    )


def _default_rule_epoch_components() -> dict[str, str]:
    """Resolve rule-owner revisions without permitting unknown epochs.

    Bootstrap is deliberately fail-closed when the official rule owners are
    unavailable.  A fake ``unknown`` value would make the resulting ledger
    impossible to audit and would allow a later proposal to use an arbitrary
    overlay fingerprint.
    """

    try:
        from chan_bsp.events import BSP_RULES_REVISION
    except Exception as exc:  # pragma: no cover - maintenance-only import path
        raise LedgerIntegrityError("BSP rules revision is unavailable") from exc
    try:
        from chan_recursive_engine.pipeline.same_level_delivery import (
            sidepath_algorithm_revision,
        )
    except Exception as exc:  # pragma: no cover - maintenance-only import path
        raise LedgerIntegrityError("sidepath algorithm revision is unavailable") from exc
    bsp_revision = str(BSP_RULES_REVISION or "").strip()
    sidepath_revision = str(sidepath_algorithm_revision() or "").strip()
    if (
        not bsp_revision
        or bsp_revision.lower() in _UNKNOWN_EPOCH_VALUES
        or not sidepath_revision
        or sidepath_revision.lower() in _UNKNOWN_EPOCH_VALUES
    ):
        raise LedgerIntegrityError("official rule revisions cannot be unknown")
    return {
        "bsp_rules_revision": bsp_revision,
        "sidepath_algorithm_revision": sidepath_revision,
        "official_engine": "sidepath_same_level",
        "historical_claim_revision": HISTORICAL_CLAIM_REVISION,
        "base_level": "5M",
    }


def _verified_rule_epoch(
    *,
    rules_fingerprint: str,
    base_level: str,
    official_engine: str,
    bsp_rules_revision: str,
    sidepath_revision: str,
    claim_revision: str,
) -> dict[str, str]:
    """Validate an epoch against the live rule owners, not caller metadata.

    A fingerprint is an assertion, not evidence.  Bootstrap and runtime
    integrity therefore resolve the actual current components and require
    every stored component (including the engine and base level) to match
    before accepting the caller-provided fingerprint.
    """

    actual = _default_rule_epoch_components()
    supplied = {
        "base_level": str(base_level or "").strip().upper(),
        "official_engine": str(official_engine or "").strip(),
        "bsp_rules_revision": str(bsp_rules_revision or "").strip(),
        "sidepath_algorithm_revision": str(sidepath_revision or "").strip(),
        "historical_claim_revision": str(claim_revision or "").strip(),
    }
    for key, expected in actual.items():
        if supplied.get(key) != str(expected):
            raise LedgerIntegrityError(
                f"historical rule epoch component mismatch: {key}"
            )
    expected_fingerprint = historical_rules_fingerprint(**{
        "base_level": supplied["base_level"],
        "official_engine": supplied["official_engine"],
        "bsp_rules_revision": supplied["bsp_rules_revision"],
        "sidepath_revision": supplied["sidepath_algorithm_revision"],
        "claim_revision": supplied["historical_claim_revision"],
    })
    if str(rules_fingerprint or "").strip() != expected_fingerprint:
        raise LedgerIntegrityError(
            "rules_fingerprint does not match the current verified rule epoch"
        )
    return {
        "rules_fingerprint": expected_fingerprint,
        **supplied,
    }


def historical_rules_fingerprint(
    *,
    base_level: str = "5M",
    official_engine: str = "sidepath_same_level",
    bsp_rules_revision: str | None = None,
    sidepath_revision: str | None = None,
    claim_revision: str = HISTORICAL_CLAIM_REVISION,
) -> str:
    """Return the fail-closed rules epoch fingerprint.

    The scanner normally receives this value from the explicit production
    overlay.  This helper is also usable by bootstrap tooling and deliberately
    includes every algorithm owner named by the plan.  Imports are lazy so
    that the ledger remains usable from a bare SQLite/maintenance process.
    """
    if not bsp_rules_revision:
        try:
            from chan_bsp.events import BSP_RULES_REVISION

            bsp_rules_revision = str(BSP_RULES_REVISION)
        except Exception as exc:
            raise LedgerIntegrityError("BSP rules revision is unavailable") from exc
    if not sidepath_revision:
        try:
            from chan_recursive_engine.pipeline.same_level_delivery import (
                sidepath_algorithm_revision,
            )

            sidepath_revision = str(sidepath_algorithm_revision())
        except Exception as exc:
            raise LedgerIntegrityError("sidepath algorithm revision is unavailable") from exc
    payload = {
        "base_level": str(base_level or "").strip().upper(),
        "official_engine": str(official_engine or "").strip(),
        "bsp_rules_revision": str(bsp_rules_revision or "").strip(),
        "sidepath_algorithm_revision": str(sidepath_revision or "").strip(),
        "historical_claim_revision": str(claim_revision or "").strip(),
    }
    if not all(payload.values()) or any(
        str(value).lower() in _UNKNOWN_EPOCH_VALUES for value in payload.values()
    ):
        raise LedgerIntegrityError("rules fingerprint requires non-empty rule fields")
    return _sha(payload)


def _explicit_path(value: Any, *path: str) -> str:
    current: Any = value
    for key in path:
        if not isinstance(current, Mapping):
            return ""
        current = current.get(key)
    return str(current or "").strip()


def _historical_claim_sources(event: Mapping[str, Any]) -> dict[str, str]:
    """Read the official event schema's three source containers explicitly.

    Do not search arbitrary nested blocks: a critical-leg fingerprint must
    never satisfy the leave or centre slot merely because a producer omitted
    one of the required containers.  The family-specific paths mirror the
    first/second/third class event producers in ``chan_bsp``.
    """

    family = str(event.get("bsp_family") or "").strip().lower()
    if family == "first":
        paths = {
            "center_source_fingerprint": (
                ("structural_candidate", "reference_center_source_fingerprint"),
            ),
            "leave_source_fingerprint": (
                ("structural_candidate", "entry_leg", "source_fingerprint"),
            ),
            "critical_source_fingerprint": (
                ("critical_leg", "source_fingerprint"),
            ),
        }
    elif family == "second":
        paths = {
            "center_source_fingerprint": (
                ("anchor_first_event", "critical_source_fingerprint"),
            ),
            "leave_source_fingerprint": (
                ("departure_leg", "source_fingerprint"),
            ),
            "critical_source_fingerprint": (
                ("critical_leg", "source_fingerprint"),
            ),
        }
    elif family == "third":
        paths = {
            "center_source_fingerprint": (
                ("center", "source_fingerprint"),
            ),
            "leave_source_fingerprint": (
                ("leave_leg", "source_fingerprint"),
            ),
            "critical_source_fingerprint": (
                ("critical_leg", "source_fingerprint"),
            ),
        }
    else:
        paths = {
            "center_source_fingerprint": (
                ("center", "source_fingerprint"),
            ),
            "leave_source_fingerprint": (
                ("leave_leg", "source_fingerprint"),
            ),
            "critical_source_fingerprint": (
                ("critical_leg", "source_fingerprint"),
            ),
        }
    return {
        key: next(
            (
                value
                for path in candidates
                if (value := _explicit_path(event, *path))
            ),
            "",
        )
        for key, candidates in paths.items()
    }


def historical_claim_projection(event: Mapping[str, Any]) -> dict[str, Any]:
    """Project only immutable morphology facts for collision detection.

    ``event_revision`` may change as a prefix grows; it is intentionally not
    part of this projection.  Conversely, source fingerprints and economic
    event fields are frozen so a reused event id with a changed shape fails
    closed instead of silently rewriting history.
    """
    sources = _historical_claim_sources(event)
    return {
        "symbol": str(event.get("symbol") or "").strip().upper(),
        "base_level": str(event.get("base_level") or "").strip().upper(),
        "target_level": str(event.get("target_level") or "").strip().upper(),
        "event_id": str(event.get("event_id") or "").strip(),
        "bsp_code": str(event.get("bsp_code") or "").strip().upper(),
        "bsp_family": str(event.get("bsp_family") or "").strip().lower(),
        "side": str(event.get("side") or "").strip().lower(),
        "event_time": str(event.get("event_time") or "").strip(),
        "event_price": str(event.get("event_price") or "").strip(),
        **sources,
    }


def historical_claim_revision(event: Mapping[str, Any]) -> str:
    """Hash the stable historical claim projection (not the raw revision)."""
    return _sha(historical_claim_projection(event))


def validate_historical_observation(
    event: Mapping[str, Any],
    *,
    trade_date: str | None = None,
    market_data_date: str | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Validate historical morphology evidence without accepting live claims.

    ``strict=False`` is retained for legacy fixtures that predate the v1
    morphology metadata.  Production proposals use strict validation; fields
    that are present are always checked in either mode.
    """
    if not isinstance(event, Mapping):
        raise LedgerIntegrityError("historical observation must be an object")
    lane = str(event.get("analysis_lane") or "").strip().lower()
    if lane != "historical_morphology":
        raise LedgerIntegrityError(f"historical observation lane mismatch: {lane or '<empty>'}")
    checks = {
        "analysis_state": (str(event.get("analysis_state") or event.get("state") or "").upper(), "MORPHOLOGY_CONFIRMED"),
        "formal_bsp": (event.get("formal_bsp"), True),
        "historical_morphology.status": (
            str(dict(event.get("historical_morphology") or {}).get("status") or "").upper(),
            "CONFIRMED",
        ),
        "interval_nesting.status": (
            str(dict(event.get("interval_nesting") or {}).get("status") or "").upper(),
            "NOT_REQUIRED",
        ),
        "actionability.status": (
            str(dict(event.get("actionability") or {}).get("status") or "").upper(),
            "HISTORICAL_ANALYSIS_ONLY",
        ),
        "trigger.status": (
            str(dict(event.get("trigger") or {}).get("status") or "").upper(),
            "NOT_APPLICABLE",
        ),
    }
    for name, (actual, expected) in checks.items():
        if actual not in ("", None) and actual != expected:
            raise LedgerIntegrityError(f"historical observation {name} must be {expected}")
        if strict and actual in ("", None):
            raise LedgerIntegrityError(f"historical observation missing {name}")
    target = str(event.get("target_level") or "").strip().upper()
    if target and target != "L1":
        raise LedgerIntegrityError("historical observation target_level must be L1")
    if strict and target != "L1":
        raise LedgerIntegrityError("historical observation requires target_level L1")
    code = str(event.get("bsp_code") or "").strip().upper()
    if code and code not in SUPPORTED_BSP_CODES:
        raise LedgerIntegrityError(f"unsupported historical bsp_code: {code}")
    if strict and not code:
        raise LedgerIntegrityError("historical observation requires bsp_code")
    family = str(event.get("bsp_family") or "").strip().lower()
    if strict and not family:
        raise LedgerIntegrityError("historical observation requires bsp_family")
    if code:
        expected_side = "buy" if code.endswith("B") else "sell"
        actual_side = str(event.get("side") or "").strip().lower()
        if actual_side and actual_side != expected_side:
            raise LedgerIntegrityError(
                f"historical observation {code} side must be {expected_side}"
            )
        if strict and not actual_side:
            raise LedgerIntegrityError("historical observation requires side")
    if strict:
        sources = _historical_claim_sources(event)
        missing_sources = [name for name, value in sources.items() if not value]
        if missing_sources:
            raise LedgerIntegrityError(
                "historical observation claim provenance missing: "
                + ", ".join(missing_sources)
            )
    revisions = dict(event.get("revisions") or {})
    event_revision = str(event.get("event_revision") or "").strip()
    if strict and not event_revision:
        raise LedgerIntegrityError("historical observation requires event_revision")
    if strict and event_revision:
        try:
            from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision

            revision_event = {
                key: value
                for key, value in dict(event).items()
                if key
                not in {
                    "market_data_date",
                    "market_data_time",
                    "market_close_time",
                    "trade_date",
                    "requested_trade_date",
                    "first_observed_trade_date",
                    "first_observed_at",
                    "first_observed_market_data_time",
                    "observation_mode",
                }
            }
            expected_revision = bsp_event_revision(revision_event)
            if event_revision != expected_revision:
                raise LedgerIntegrityError("historical observation event_revision mismatch")
            configured_rules = str(revisions.get("bsp_rules_revision") or "").strip()
            if strict and configured_rules != str(BSP_RULES_REVISION):
                raise LedgerIntegrityError("historical observation BSP rules revision mismatch")
        except ImportError:
            # A maintenance process without chan_bsp can still validate lane
            # and claim shape; production imports the official package.
            if strict and not revisions.get("bsp_rules_revision"):
                raise LedgerIntegrityError("historical observation missing BSP rules revision")
    critical = event.get("critical_leg")
    critical_map = dict(critical) if isinstance(critical, Mapping) else {}
    roots_raw = critical_map.get("root_l0_segment_indices") or event.get("target_critical_leg_root_l0_range") or []
    try:
        roots = [int(value) for value in roots_raw]
    except (TypeError, ValueError):
        roots = []
    as_of = dict(event.get("as_of") or {})
    as_of_idx = event.get("as_of_root_l0_idx")
    if as_of_idx in (None, ""):
        as_of_idx = as_of.get("root_l0_idx")
    if strict and (not roots or as_of_idx in (None, "")):
        raise LedgerIntegrityError("historical observation critical roots/as-of cutoff missing")
    if roots and as_of_idx not in (None, "") and max(roots) >= int(as_of_idx):
        raise LedgerIntegrityError("historical observation critical root is not before as-of cutoff")
    event_time = str(event.get("event_time") or event.get("detected_at") or "").strip()
    event_price = event.get("event_price")
    if strict and event_price in (None, ""):
        raise LedgerIntegrityError("historical observation requires event_price")
    market_time = str(event.get("market_data_time") or event.get("market_close_time") or "").strip()
    if strict and (not event_time or not market_time):
        raise LedgerIntegrityError(
            "historical observation requires event_time and market_data_time"
        )
    if strict and event_time and market_time:
        try:
            event_dt = datetime.fromisoformat(event_time.replace("Z", "+00:00"))
            market_dt = datetime.fromisoformat(market_time.replace("Z", "+00:00"))
            if event_dt.tzinfo is None and market_dt.tzinfo is not None:
                event_dt = event_dt.replace(tzinfo=market_dt.tzinfo)
            elif market_dt.tzinfo is None and event_dt.tzinfo is not None:
                market_dt = market_dt.replace(tzinfo=event_dt.tzinfo)
            if market_data_date and market_dt.date().isoformat() != str(market_data_date):
                raise LedgerIntegrityError(
                    "historical observation market_data_time/date mismatch"
                )
            if event_dt > market_dt:
                raise LedgerIntegrityError("historical observation event_time is after market_data_time")
        except (TypeError, ValueError):
            raise LedgerIntegrityError("historical observation time fields are invalid")
    if strict and not market_data_date:
        raise LedgerIntegrityError("historical observation requires market_data_date")
    event_market_date = str(event.get("market_data_date") or "").strip()
    if strict and not event_market_date:
        raise LedgerIntegrityError("historical observation raw market_data_date is required")
    if market_data_date and event_market_date and event_market_date != str(market_data_date):
        raise LedgerIntegrityError("historical observation raw market_data_date mismatch")
    if trade_date and market_data_date and str(trade_date) != str(market_data_date):
        raise LedgerIntegrityError("historical observation market_data_date mismatch")
    if strict and trade_date:
        observed_date = str(event.get("market_data_date") or event.get("trade_date") or "")
        if not observed_date or observed_date != str(trade_date):
            raise LedgerIntegrityError("historical observation trade date mismatch")
    first_date = str(event.get("first_observed_trade_date") or "").strip()
    first_at = str(event.get("first_observed_at") or "").strip()
    first_market_time = str(event.get("first_observed_market_data_time") or "").strip()
    if strict and (not first_date or not first_at or not first_market_time):
        raise LedgerIntegrityError("historical observation first-observed fields are required")
    if strict and first_date != str(market_data_date):
        raise LedgerIntegrityError("historical observation first_observed_trade_date mismatch")
    if strict and first_market_time != market_time:
        raise LedgerIntegrityError(
            "historical observation first_observed_market_data_time mismatch"
        )
    return {
        "ok": True,
        "historical_claim_revision": historical_claim_revision(event),
        "rules_revision": str(dict(event.get("revisions") or {}).get("bsp_rules_revision") or ""),
    }


def event_identity(*, rules_fingerprint: str, symbol: str, event_id: str) -> tuple[str, str, str]:
    rules = str(rules_fingerprint or "").strip()
    code = str(symbol or "").strip().upper()
    identifier = str(event_id or "").strip()
    if not rules or not code or not identifier:
        raise LedgerIntegrityError("event identity requires rules_fingerprint, symbol and event_id")
    return rules, code, identifier


def _event_revision(event: Mapping[str, Any]) -> str:
    explicit = str(event.get("event_revision") or "").strip()
    if explicit:
        return explicit
    payload = {key: value for key, value in dict(event).items() if key not in {"event_revision", "generated_at"}}
    return _sha(payload)


def _claim_payload(event: Mapping[str, Any]) -> dict[str, Any]:
    """Fields that must never change under one stable event identity."""
    return historical_claim_projection(event)


def _analysis_lane(event: Mapping[str, Any], *, bootstrap: bool = False) -> str:
    lane = str(event.get("analysis_lane") or "").strip().lower()
    if bootstrap and not lane:
        lane = "retrospective_bootstrap"
    if lane in _CURRENT_LANES:
        raise LedgerIntegrityError(
            "historical ledger rejects current_growth/causal anchor event: " + lane
        )
    if lane not in _EVENT_LANES:
        raise LedgerIntegrityError(
            "historical ledger requires historical_morphology lane, got: " + (lane or "<empty>")
        )
    return lane


def normalize_historical_event(
    event: Mapping[str, Any],
    *,
    rules_fingerprint: str,
    bootstrap: bool = False,
) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise LedgerIntegrityError("historical event must be an object")
    rules, symbol, event_id = event_identity(
        rules_fingerprint=rules_fingerprint,
        symbol=str(event.get("symbol") or ""),
        event_id=str(event.get("event_id") or ""),
    )
    lane = _analysis_lane(event, bootstrap=bootstrap)
    revision = _event_revision(event)
    claim = _claim_payload(event)
    if (
        (event.get("formal_bsp") is True or str(event.get("analysis_state") or "").strip())
        and any(
            not claim.get(name)
            for name in (
                "center_source_fingerprint",
                "leave_source_fingerprint",
                "critical_source_fingerprint",
            )
        )
    ):
        raise LedgerIntegrityError("historical event claim provenance is incomplete")
    if not claim["bsp_code"] or claim["side"] not in {"buy", "sell"}:
        raise LedgerIntegrityError("historical event claim is missing bsp_code/side")
    return {
        "rules_fingerprint": rules,
        "symbol": symbol,
        "event_id": event_id,
        "event_revision": revision,
        "historical_claim_revision": historical_claim_revision(event),
        "analysis_lane": lane,
        "claim_fingerprint": _sha(claim),
        "claim": claim,
        "raw": dict(event),
    }


class HistoricalLedger:
    """SQLite-backed append-only historical event store."""

    def __init__(self, path: str | Path, *, timeout: float = 30.0) -> None:
        self.path = Path(path)
        self.timeout = float(timeout)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.path),
            timeout=self.timeout,
            isolation_level=None,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA recursive_triggers=ON")
        # WAL + FULL is the required durability pair.  Do not silently accept
        # a weaker journal/sync mode from a user connection.
        journal = str(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]).upper()
        connection.execute("PRAGMA synchronous=FULL")
        sync_row = connection.execute("PRAGMA synchronous").fetchone()
        sync = int(sync_row[0]) if sync_row is not None else -1
        if journal != "WAL" or sync != 2:
            connection.close()
            raise LedgerIntegrityError(f"SQLite durability invariant failed: journal={journal} synchronous={sync}")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS ledger_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rule_epochs (
                    epoch_id TEXT PRIMARY KEY,
                    rules_fingerprint TEXT NOT NULL UNIQUE,
                    bsp_rules_revision TEXT NOT NULL,
                    sidepath_algorithm_revision TEXT NOT NULL,
                    official_engine TEXT NOT NULL,
                    historical_claim_revision TEXT NOT NULL,
                    base_level TEXT NOT NULL,
                    migration_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ledger_runs (
                    run_id TEXT PRIMARY KEY,
                    trade_date TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    base_generation TEXT NOT NULL,
                    rules_fingerprint TEXT NOT NULL,
                    coverage_passed INTEGER NOT NULL CHECK (coverage_passed IN (0,1)),
                    terminal_status TEXT NOT NULL DEFAULT 'PROPOSED',
                    delivery_state TEXT NOT NULL DEFAULT 'NOT_SENT',
                    proposal_digest TEXT NOT NULL,
                    coverage_digest TEXT NOT NULL DEFAULT '',
                    causal_observer_capability TEXT NOT NULL DEFAULT '',
                    event_count INTEGER NOT NULL DEFAULT 0,
                    digest_schema_version TEXT NOT NULL DEFAULT 'a_share_historical_ledger_digest_v2',
                    committed_generation TEXT,
                    committed_at TEXT,
                    ledger_path TEXT NOT NULL DEFAULT '',
                    delivery_kind TEXT NOT NULL DEFAULT 'a_share_daily_report',
                    provider_key_id TEXT NOT NULL DEFAULT 'NONE',
                    provider_chat_hash TEXT NOT NULL DEFAULT 'NONE',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS committed_runs (
                    run_id TEXT PRIMARY KEY,
                    base_generation TEXT NOT NULL,
                    committed_generation TEXT NOT NULL UNIQUE,
                    proposal_digest TEXT NOT NULL,
                    committed_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES ledger_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS historical_events (
                    rules_fingerprint TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    event_revision TEXT NOT NULL,
                    historical_claim_revision TEXT NOT NULL DEFAULT '',
                    analysis_lane TEXT NOT NULL,
                    claim_fingerprint TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    base_level TEXT NOT NULL DEFAULT '',
                    target_level TEXT NOT NULL DEFAULT '',
                    bsp_code TEXT NOT NULL DEFAULT '',
                    bsp_family TEXT NOT NULL DEFAULT '',
                    side TEXT NOT NULL DEFAULT '',
                    event_time TEXT NOT NULL DEFAULT '',
                    event_price TEXT NOT NULL DEFAULT '',
                    first_observed_at TEXT NOT NULL,
                    first_trade_date TEXT NOT NULL,
                    first_observed_market_data_time TEXT NOT NULL DEFAULT '',
                    observation_mode TEXT NOT NULL DEFAULT 'production',
                    committed_run_id TEXT NOT NULL,
                    raw_json TEXT NOT NULL,
                    PRIMARY KEY (rules_fingerprint, symbol, event_id),
                    UNIQUE (rules_fingerprint, event_id),
                    CHECK (analysis_lane IN ('historical_morphology','historical','retrospective_bootstrap'))
                );
                CREATE TABLE IF NOT EXISTS historical_event_observations (
                    rules_fingerprint TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    event_revision TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    raw_json TEXT NOT NULL,
                    PRIMARY KEY (rules_fingerprint, symbol, event_id, event_revision),
                    FOREIGN KEY (rules_fingerprint, symbol, event_id)
                        REFERENCES historical_events(rules_fingerprint, symbol, event_id)
                );
                CREATE TABLE IF NOT EXISTS ledger_event_proposals (
                    run_id TEXT NOT NULL,
                    rules_fingerprint TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    event_revision TEXT NOT NULL,
                    historical_claim_revision TEXT NOT NULL DEFAULT '',
                    analysis_lane TEXT NOT NULL,
                    claim_fingerprint TEXT NOT NULL,
                    raw_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, rules_fingerprint, symbol, event_id),
                    FOREIGN KEY (run_id) REFERENCES ledger_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS ledger_recovery_audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    from_status TEXT NOT NULL,
                    to_status TEXT NOT NULL,
                    from_delivery_state TEXT NOT NULL,
                    to_delivery_state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    audit_type TEXT NOT NULL DEFAULT 'STATE_TRANSITION',
                    proof_digest TEXT NOT NULL DEFAULT '',
                    replacement_run_id TEXT NOT NULL DEFAULT '',
                    replacement_generation TEXT NOT NULL DEFAULT '',
                    resolution TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (run_id) REFERENCES ledger_runs(run_id)
                );
                CREATE TRIGGER IF NOT EXISTS ledger_recovery_audit_no_update
                BEFORE UPDATE ON ledger_recovery_audit
                BEGIN SELECT RAISE(ABORT, 'ledger_recovery_audit is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS ledger_recovery_audit_no_delete
                BEFORE DELETE ON ledger_recovery_audit
                BEGIN SELECT RAISE(ABORT, 'ledger_recovery_audit is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS historical_events_no_update
                BEFORE UPDATE ON historical_events
                BEGIN SELECT RAISE(ABORT, 'historical_events is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS historical_events_no_delete
                BEFORE DELETE ON historical_events
                BEGIN SELECT RAISE(ABORT, 'historical_events is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS historical_observations_no_update
                BEFORE UPDATE ON historical_event_observations
                BEGIN SELECT RAISE(ABORT, 'historical_event_observations is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS historical_observations_no_delete
                BEFORE DELETE ON historical_event_observations
                BEGIN SELECT RAISE(ABORT, 'historical_event_observations is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS historical_proposals_no_update
                BEFORE UPDATE ON ledger_event_proposals
                BEGIN SELECT RAISE(ABORT, 'ledger_event_proposals is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS historical_proposals_no_delete
                BEFORE DELETE ON ledger_event_proposals
                BEGIN SELECT RAISE(ABORT, 'ledger_event_proposals is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS committed_runs_no_update
                BEFORE UPDATE ON committed_runs
                BEGIN SELECT RAISE(ABORT, 'committed_runs is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS committed_runs_no_delete
                BEFORE DELETE ON committed_runs
                BEGIN SELECT RAISE(ABORT, 'committed_runs is append-only'); END;
                """
            )
            # A pre-release v1 database may already exist.  Add only
            # defaulted metadata columns; event rows remain append-only.
            additions = {
                "ledger_runs": {
                    "coverage_digest": "TEXT NOT NULL DEFAULT ''",
                    "causal_observer_capability": "TEXT NOT NULL DEFAULT ''",
                    "event_count": "INTEGER NOT NULL DEFAULT 0",
                    "digest_schema_version": "TEXT NOT NULL DEFAULT 'a_share_historical_ledger_digest_v2'",
                    "committed_generation": "TEXT",
                    "committed_at": "TEXT",
                    "ledger_path": "TEXT NOT NULL DEFAULT ''",
                    "delivery_kind": "TEXT NOT NULL DEFAULT 'a_share_daily_report'",
                    "provider_key_id": "TEXT NOT NULL DEFAULT 'NONE'",
                    "provider_chat_hash": "TEXT NOT NULL DEFAULT 'NONE'",
                },
                "historical_events": {
                    "historical_claim_revision": "TEXT NOT NULL DEFAULT ''",
                    "name": "TEXT NOT NULL DEFAULT ''",
                    "base_level": "TEXT NOT NULL DEFAULT ''",
                    "target_level": "TEXT NOT NULL DEFAULT ''",
                    "bsp_code": "TEXT NOT NULL DEFAULT ''",
                    "bsp_family": "TEXT NOT NULL DEFAULT ''",
                    "side": "TEXT NOT NULL DEFAULT ''",
                    "event_time": "TEXT NOT NULL DEFAULT ''",
                    "event_price": "TEXT NOT NULL DEFAULT ''",
                    "first_observed_market_data_time": "TEXT NOT NULL DEFAULT ''",
                    "observation_mode": "TEXT NOT NULL DEFAULT 'production'",
                },
                "ledger_event_proposals": {
                    "historical_claim_revision": "TEXT NOT NULL DEFAULT ''",
                },
                "ledger_recovery_audit": {
                    "audit_type": "TEXT NOT NULL DEFAULT 'STATE_TRANSITION'",
                    "proof_digest": "TEXT NOT NULL DEFAULT ''",
                    "replacement_run_id": "TEXT NOT NULL DEFAULT ''",
                    "replacement_generation": "TEXT NOT NULL DEFAULT ''",
                    "resolution": "TEXT NOT NULL DEFAULT ''",
                },
            }
            for table, columns in additions.items():
                existing_columns = {
                    str(row[1])
                    for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
                }
                for name, definition in columns.items():
                    if name not in existing_columns:
                        connection.execute(
                            f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
                        )
            existing_schema = connection.execute(
                "SELECT value FROM ledger_meta WHERE key='schema_version'"
            ).fetchone()
            if existing_schema is not None and str(existing_schema[0]) != SCHEMA_VERSION:
                raise LedgerIntegrityError(
                    f"historical ledger schema mismatch: {existing_schema[0]} != {SCHEMA_VERSION}"
                )
            connection.execute(
                "INSERT OR IGNORE INTO ledger_meta(key,value) VALUES('schema_version',?)",  # pragma: no cover
                (SCHEMA_VERSION,),
            )
        except sqlite3.Error:
            raise
        finally:
            connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()

    def _meta(self, connection: sqlite3.Connection, key: str) -> str | None:
        row = connection.execute("SELECT value FROM ledger_meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row is not None else None

    def metadata(self) -> dict[str, str]:
        connection = self._connect()
        try:
            return {str(row["key"]): str(row["value"]) for row in connection.execute("SELECT key,value FROM ledger_meta")}
        finally:
            connection.close()

    def bootstrap(
        self,
        *,
        base_generation: str,
        rules_fingerprint: str,
        explicit: bool,
        no_send: bool,
        mode: str = LEDGER_MODE,
        base_level: str = "5M",
        official_engine: str = "sidepath_same_level",
        bsp_rules_revision: str | None = None,
        sidepath_revision: str | None = None,
        claim_revision: str = HISTORICAL_CLAIM_REVISION,
    ) -> dict[str, Any]:
        if not explicit or not no_send:
            raise LedgerBootstrapRequired("bootstrap requires explicit flag and --no-send")
        if str(mode) != LEDGER_MODE:
            raise LedgerBootstrapRequired(f"bootstrap mode must be {LEDGER_MODE}")
        generation = str(base_generation or "").strip()
        rules = str(rules_fingerprint or "").strip()
        if not generation or not rules:
            raise LedgerIntegrityError("bootstrap requires base_generation and rules_fingerprint")
        if str(claim_revision or "").strip() != HISTORICAL_CLAIM_REVISION:
            raise LedgerIntegrityError("bootstrap historical claim revision mismatch")
        defaults = _default_rule_epoch_components()
        epoch = {
            "rules_fingerprint": rules,
            "base_level": str(base_level or defaults["base_level"]).strip().upper(),
            "official_engine": str(official_engine or defaults["official_engine"]).strip(),
            "bsp_rules_revision": str(bsp_rules_revision or defaults["bsp_rules_revision"]).strip(),
            "sidepath_algorithm_revision": str(
                sidepath_revision or defaults["sidepath_algorithm_revision"]
            ).strip(),
            "historical_claim_revision": str(claim_revision or "").strip(),
        }
        epoch = _verified_rule_epoch(
            rules_fingerprint=rules,
            base_level=epoch["base_level"],
            official_engine=epoch["official_engine"],
            bsp_rules_revision=epoch["bsp_rules_revision"],
            sidepath_revision=epoch["sidepath_algorithm_revision"],
            claim_revision=epoch["historical_claim_revision"],
        )
        epoch_digest = _rule_epoch_semantic_digest(epoch)
        with self._transaction() as connection:
            current_generation = self._meta(connection, "base_generation")
            current_rules = self._meta(connection, "rules_fingerprint")
            if current_generation and current_generation != generation:
                raise LedgerGenerationMismatch("base_generation already initialized")
            if current_rules and current_rules != rules:
                raise LedgerGenerationMismatch("rules_fingerprint already initialized")
            # Bootstrap establishes an immutable baseline.  It is intentionally
            # incomplete until the retrospective proposal is committed; the
            # commit transaction flips this bit together with generation CAS.
            existing_complete = self._meta(connection, "bootstrap_complete")
            if existing_complete == "true":
                self._assert_runtime_integrity(
                    connection,
                    base_generation=generation,
                    rules_fingerprint=rules,
                    allow_bootstrap_incomplete=False,
                )
                return {
                    "ok": True,
                    "mode": mode,
                    "base_generation": generation,
                    "rules_fingerprint": rules,
                    "bootstrap_complete": True,
                    "historical_claim_revision": HISTORICAL_CLAIM_REVISION,
                    "rule_epoch_semantic_digest": epoch_digest,
                    "idempotent": True,
                }
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('base_generation',?)", (generation,))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('generation',?)", (generation,))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('bootstrap_seed_generation',?)", (generation,))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('rules_fingerprint',?)", (rules,))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('bootstrap_mode',?)", (mode,))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('bootstrapped_at',?)", (_now(),))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('bootstrap_complete',?)", ("false",))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('historical_claim_revision',?)", (HISTORICAL_CLAIM_REVISION,))
            connection.execute("INSERT OR REPLACE INTO ledger_meta(key,value) VALUES('rule_epoch_semantic_digest',?)", (epoch_digest,))
            connection.execute(
                "INSERT OR IGNORE INTO rule_epochs(epoch_id,rules_fingerprint,bsp_rules_revision,sidepath_algorithm_revision,official_engine,historical_claim_revision,base_level,migration_reason,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    "epoch_" + hashlib.sha256(rules.encode("utf-8")).hexdigest()[:24],
                    rules,
                    epoch["bsp_rules_revision"],
                    epoch["sidepath_algorithm_revision"],
                    epoch["official_engine"],
                    epoch["historical_claim_revision"],
                    epoch["base_level"],
                    "explicit retrospective bootstrap",
                    _now(),
                ),
            )
        return {
            "ok": True,
            "mode": mode,
            "base_generation": generation,
            "rules_fingerprint": rules,
            "generation": generation,
            "bootstrap_complete": False,
            "historical_claim_revision": HISTORICAL_CLAIM_REVISION,
            "rule_epoch_semantic_digest": epoch_digest,
            "idempotent": False,
        }

    def _assert_runtime_integrity(
        self,
        connection: sqlite3.Connection,
        *,
        base_generation: str,
        rules_fingerprint: str,
        allow_bootstrap_incomplete: bool,
    ) -> None:
        """Fail closed on the complete bootstrap and immutable rule epoch.

        Generation and rules checks alone are insufficient: an operator can
        otherwise flip one metadata field or replace the epoch row while the
        same fingerprint still appears to match.  This routine is called from
        both proposal and commit transactions so the check is atomic with the
        state transition.
        """

        generation = self._meta(connection, "generation") or self._meta(
            connection, "base_generation"
        )
        configured_base = self._meta(connection, "base_generation")
        rules = self._meta(connection, "rules_fingerprint")
        bootstrap_complete = self._meta(connection, "bootstrap_complete")
        if not generation or not configured_base or not rules:
            raise LedgerBootstrapRequired("historical ledger is not bootstrapped")
        if generation != str(base_generation) or configured_base != str(base_generation):
            raise LedgerGenerationMismatch(
                f"ledger generation mismatch: expected {generation}, received {base_generation}"
            )
        if rules != str(rules_fingerprint):
            raise LedgerGenerationMismatch(
                f"ledger rules fingerprint mismatch: expected {rules}, received {rules_fingerprint}"
            )
        if bootstrap_complete != "true" and not allow_bootstrap_incomplete:
            raise LedgerBootstrapRequired("historical ledger bootstrap is incomplete")
        claim_meta = self._meta(connection, "historical_claim_revision")
        if claim_meta != HISTORICAL_CLAIM_REVISION:
            raise LedgerIntegrityError("historical claim revision metadata mismatch")
        epoch_row = connection.execute(
            "SELECT * FROM rule_epochs WHERE rules_fingerprint=?", (str(rules_fingerprint),)
        ).fetchone()
        if epoch_row is None:
            raise LedgerIntegrityError("historical ledger rule epoch is missing")
        epoch = dict(epoch_row)
        for key in (
            "rules_fingerprint",
            "bsp_rules_revision",
            "sidepath_algorithm_revision",
            "official_engine",
            "historical_claim_revision",
            "base_level",
        ):
            value = str(epoch.get(key) or "").strip()
            if not value or value.lower() in _UNKNOWN_EPOCH_VALUES:
                raise LedgerIntegrityError(f"historical ledger rule epoch field is unknown: {key}")
        if str(epoch.get("historical_claim_revision")) != claim_meta:
            raise LedgerIntegrityError("historical ledger rule epoch claim revision mismatch")
        verified_epoch = _verified_rule_epoch(
            rules_fingerprint=str(epoch.get("rules_fingerprint") or ""),
            base_level=str(epoch.get("base_level") or ""),
            official_engine=str(epoch.get("official_engine") or ""),
            bsp_rules_revision=str(epoch.get("bsp_rules_revision") or ""),
            sidepath_revision=str(epoch.get("sidepath_algorithm_revision") or ""),
            claim_revision=str(epoch.get("historical_claim_revision") or ""),
        )
        if any(
            str(epoch.get(key) or "") != str(value)
            for key, value in verified_epoch.items()
        ):
            raise LedgerIntegrityError("historical ledger rule epoch differs from current components")
        expected_digest = _rule_epoch_semantic_digest(epoch)
        stored_digest = self._meta(connection, "rule_epoch_semantic_digest")
        if not stored_digest or stored_digest != expected_digest:
            raise LedgerIntegrityError("historical ledger rule epoch semantic digest mismatch")

    def _assert_generation(
        self,
        connection: sqlite3.Connection,
        *,
        base_generation: str,
        rules_fingerprint: str,
        bootstrap: bool,
    ) -> None:
        self._assert_runtime_integrity(
            connection,
            base_generation=base_generation,
            rules_fingerprint=rules_fingerprint,
            allow_bootstrap_incomplete=bool(bootstrap),
        )

    def propose(
        self,
        *,
        run_id: str,
        trade_date: str,
        base_generation: str,
        rules_fingerprint: str,
        events: Sequence[Mapping[str, Any]],
        coverage_passed: bool,
        mode: str = "production",
        bootstrap: bool = False,
        coverage_digest: str = "",
        causal_observer_capability: str = "",
        current_growth_isolated: bool = True,
        digest_schema_version: str = PROPOSAL_DIGEST_SCHEMA_VERSION,
        delivery_kind: str = DEFAULT_DELIVERY_KIND,
        provider_key_id: str = NO_SEND_PROVIDER_KEY_ID,
        provider_chat_hash: str = NO_SEND_PROVIDER_CHAT_HASH,
    ) -> dict[str, Any]:
        if not coverage_passed:
            raise LedgerCoverageError("coverage gate must pass before historical ledger proposal")
        if mode not in {"production", LEDGER_MODE}:
            raise LedgerIntegrityError(f"unsupported historical ledger mode: {mode}")
        run = str(run_id or "").strip()
        if not run:
            raise LedgerIntegrityError("run_id is required")
        delivery_kind = str(delivery_kind or "").strip()
        if not delivery_kind:
            raise LedgerIntegrityError("delivery_kind is required")
        provider_key_id = str(provider_key_id or "").strip()
        provider_chat_hash = str(provider_chat_hash or "").strip()
        if not provider_key_id or not provider_chat_hash:
            raise LedgerIntegrityError(
                "immutable provider key id and chat identity are required; use NONE for an explicit no-send run"
            )
        if (provider_key_id == NO_SEND_PROVIDER_KEY_ID) != (
            provider_chat_hash == NO_SEND_PROVIDER_CHAT_HASH
        ):
            raise LedgerIntegrityError("provider key/chat no-send sentinels must be paired")
        if provider_key_id != NO_SEND_PROVIDER_KEY_ID:
            if not re.fullmatch(r"hmac-sha256:[0-9a-f]{24}", provider_key_id):
                raise LedgerIntegrityError("provider_key_id is not a token-derived HMAC key id")
            if not re.fullmatch(r"[0-9a-f]{64}", provider_chat_hash):
                raise LedgerIntegrityError("provider_chat_hash is not a canonical SHA-256 chat identity")
        normalized = [
            normalize_historical_event(event, rules_fingerprint=rules_fingerprint, bootstrap=mode == LEDGER_MODE or bootstrap)
            for event in events
        ]
        # Duplicate identity in one report is a stable-claim collision unless
        # the exact raw revision is repeated, in which case it is idempotent.
        by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        for event in normalized:
            key = event_identity(
                rules_fingerprint=event["rules_fingerprint"],
                symbol=event["symbol"],
                event_id=event["event_id"],
            )
            old = by_key.get(key)
            if old is not None:
                if old["claim_fingerprint"] != event["claim_fingerprint"]:
                    raise LedgerCollisionError(f"stable claim collision in proposal: {key}")
                if (
                    old["event_revision"] == event["event_revision"]
                    and _canonical(old["raw"]) != _canonical(event["raw"])
                ):
                    raise LedgerCollisionError(
                        f"raw revision collision in proposal: {key}/{event['event_revision']}"
                    )
                continue
            by_key[key] = event
        coverage_digest = str(coverage_digest or "").strip() or _sha(
            {"coverage_passed": bool(coverage_passed)}
        )
        if not current_growth_isolated:
            raise LedgerCoverageError("current-growth isolation gate must pass")
        if str(digest_schema_version) != PROPOSAL_DIGEST_SCHEMA_VERSION:
            raise LedgerIntegrityError("unsupported proposal digest schema")
        digest = _proposal_digest(
            run_id=run,
            trade_date=str(trade_date),
            base_generation=str(base_generation),
            rules_fingerprint=str(rules_fingerprint),
            events=(
                {**event, "observation_mode": mode, "raw": event["raw"]}
                for event in by_key.values()
            ),
            coverage_digest=coverage_digest,
            coverage_passed=coverage_passed,
            current_growth_isolated=current_growth_isolated,
            causal_observer_capability=causal_observer_capability,
            event_count=len(by_key),
            digest_schema_version=digest_schema_version,
        )
        with self._transaction() as connection:
            self._assert_generation(
                connection,
                base_generation=base_generation,
                rules_fingerprint=rules_fingerprint,
                bootstrap=bootstrap or mode == LEDGER_MODE,
            )
            existing = connection.execute("SELECT * FROM ledger_runs WHERE run_id=?", (run,)).fetchone()
            if existing is not None:
                if str(existing["proposal_digest"]) != digest:
                    raise LedgerCollisionError(f"run proposal digest collision: {run}")
                existing_kind = str(existing["delivery_kind"] or DEFAULT_DELIVERY_KIND)
                if existing_kind != delivery_kind:
                    raise LedgerCollisionError(f"run delivery kind collision: {run}")
                if str(existing["provider_key_id"] or "") != provider_key_id:
                    raise LedgerCollisionError(f"run provider key id collision: {run}")
                if str(existing["provider_chat_hash"] or "") != provider_chat_hash:
                    raise LedgerCollisionError(f"run provider chat identity collision: {run}")
                return {
                    "ok": True,
                    "status": str(existing["terminal_status"]),
                    "run_id": run,
                    "proposal_digest": digest,
                    "event_count": len(by_key),
                    "provider_key_id": provider_key_id,
                    "provider_chat_hash": provider_chat_hash,
                    "idempotent": True,
                }
            # A generation is a compare-and-swap token, not a reusable config
            # label.  Only one run may stage against the current token; a
            # second proposal from the same base is rejected before it can
            # race a commit or recovery.
            active = connection.execute(
                "SELECT run_id,terminal_status FROM ledger_runs "
                "WHERE base_generation=? AND run_id<>? "
                "AND terminal_status IN ('PROPOSED','SUCCEEDED','DELIVERY_UNCERTAIN','RECONCILED') "
                "ORDER BY created_at LIMIT 1",
                (str(base_generation), run),
            ).fetchone()
            if active is not None:
                raise LedgerGenerationMismatch(
                    "base_generation already has a proposal: "
                    + str(active["run_id"])
                )
            now = _now()
            connection.execute(
                "INSERT INTO ledger_runs(run_id,trade_date,mode,base_generation,rules_fingerprint,coverage_passed,terminal_status,delivery_state,proposal_digest,coverage_digest,causal_observer_capability,event_count,digest_schema_version,ledger_path,delivery_kind,provider_key_id,provider_chat_hash,created_at,updated_at) VALUES(?,?,?,?,?,?, 'PROPOSED','NOT_SENT',?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run,
                    str(trade_date),
                    mode,
                    str(base_generation),
                    str(rules_fingerprint),
                    1,
                    digest,
                    coverage_digest,
                    str(causal_observer_capability),
                    len(by_key),
                    str(digest_schema_version),
                    str(self.path.resolve()),
                    delivery_kind,
                    provider_key_id,
                    provider_chat_hash,
                    now,
                    now,
                ),
            )
            for event in by_key.values():
                connection.execute(
                    "INSERT INTO ledger_event_proposals(run_id,rules_fingerprint,symbol,event_id,event_revision,historical_claim_revision,analysis_lane,claim_fingerprint,raw_json) VALUES(?,?,?,?,?,?,?,?,?)",
                    (run, event["rules_fingerprint"], event["symbol"], event["event_id"], event["event_revision"], event["historical_claim_revision"], event["analysis_lane"], event["claim_fingerprint"], _json(event["raw"])),
                )
        return {
            "ok": True,
            "status": "PROPOSED",
            "run_id": run,
            "proposal_digest": digest,
            "event_count": len(by_key),
            "coverage_digest": coverage_digest,
            "digest_schema_version": digest_schema_version,
            "provider_key_id": provider_key_id,
            "provider_chat_hash": provider_chat_hash,
            "idempotent": False,
        }

    def commit(
        self,
        *,
        run_id: str,
        terminal_status: str,
        delivery_state: str,
        coverage_passed: bool | None = None,
        _connection: sqlite3.Connection | None = None,
        _allow_abandoned: bool = False,
    ) -> dict[str, Any]:
        run = str(run_id or "").strip()
        status = str(terminal_status or "").upper()
        delivery = str(delivery_state or "").upper()
        if status != _TERMINAL_SUCCESS:
            raise LedgerTerminalStateError("historical ledger commit requires terminal SUCCEEDED")
        if delivery in _UNCERTAIN_DELIVERY:
            raise LedgerTerminalStateError("delivery uncertain cannot commit historical ledger")
        if _allow_abandoned and _connection is None:
            raise LedgerTerminalStateError("abandoned commit is only available inside proof-validated atomic recovery")
        transaction = self._transaction() if _connection is None else nullcontext(_connection)
        with transaction as connection:
            row = connection.execute("SELECT * FROM ledger_runs WHERE run_id=?", (run,)).fetchone()
            if row is None:
                raise HistoricalLedgerError(f"unknown historical ledger run: {run}")
            if coverage_passed is False or int(row["coverage_passed"]) != 1:
                raise LedgerCoverageError("coverage gate was not passed for proposal")
            if str(row["terminal_status"]) == _TERMINAL_SUCCESS:
                committed = connection.execute(
                    "SELECT * FROM committed_runs WHERE run_id=?", (run,)
                ).fetchone()
                result = {
                    "ok": True,
                    "status": "SUCCEEDED",
                    "run_id": run,
                    "event_count": connection.execute(
                        "SELECT COUNT(*) FROM historical_events WHERE committed_run_id=?",
                        (run,),
                    ).fetchone()[0],
                    "observation_count": connection.execute(
                        "SELECT COUNT(*) FROM historical_event_observations WHERE run_id=?",
                        (run,),
                    ).fetchone()[0],
                    "idempotent": True,
                }
                if committed is not None:
                    result.update(
                        {
                            "base_generation": str(committed["base_generation"]),
                            "generation": str(committed["committed_generation"]),
                            "committed_generation": str(committed["committed_generation"]),
                        }
                    )
                elif row["committed_generation"]:
                    result.update(
                        {
                            "base_generation": str(row["base_generation"]),
                            "generation": str(row["committed_generation"]),
                            "committed_generation": str(row["committed_generation"]),
                        }
                    )
                return result
            if str(row["terminal_status"]) == "ABANDONED" and not _allow_abandoned:
                raise LedgerTerminalStateError("abandoned historical ledger run cannot commit")
            if str(row["terminal_status"]) == "DELIVERY_UNCERTAIN":
                raise LedgerTerminalStateError(
                    "delivery uncertain cannot commit before explicit reconciliation"
                )
            if str(row["terminal_status"]) == "RECONCILED" and str(
                row["delivery_state"] or ""
            ).upper() not in {"RECONCILED_SENT", "RECONCILED_DELIVERED"}:
                raise LedgerTerminalStateError(
                    "reconciled run is not explicitly confirmed delivered"
                )
            base_generation = str(row["base_generation"] or "").strip()
            rules_fingerprint = str(row["rules_fingerprint"] or "").strip()
            bootstrap_commit = str(row["mode"] or "") == LEDGER_MODE
            self._assert_runtime_integrity(
                connection,
                base_generation=base_generation,
                rules_fingerprint=rules_fingerprint,
                allow_bootstrap_incomplete=bootstrap_commit,
            )
            proposals = connection.execute(
                "SELECT * FROM ledger_event_proposals WHERE run_id=? ORDER BY symbol,event_id",
                (run,),
            ).fetchall()
            proposal_events: list[dict[str, Any]] = []
            for proposal in proposals:
                try:
                    raw_event = json.loads(str(proposal["raw_json"]))
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise LedgerIntegrityError(
                        f"invalid proposal raw_json: {proposal['symbol']}/{proposal['event_id']}"
                    ) from exc
                if not isinstance(raw_event, Mapping):
                    raise LedgerIntegrityError(
                        f"proposal raw_json must be an object: {proposal['symbol']}/{proposal['event_id']}"
                    )
                normalized = normalize_historical_event(
                    raw_event,
                    rules_fingerprint=rules_fingerprint,
                    bootstrap=bootstrap_commit,
                )
                for field in (
                    "symbol",
                    "event_id",
                    "event_revision",
                    "historical_claim_revision",
                    "analysis_lane",
                    "claim_fingerprint",
                ):
                    expected = str(normalized[field])
                    actual = str(proposal[field] or "")
                    if actual != expected:
                        raise LedgerIntegrityError(
                            f"ledger event proposal {field} mismatch: "
                            f"{proposal['symbol']}/{proposal['event_id']}"
                        )
                proposal_events.append(
                    {
                        "rules_fingerprint": rules_fingerprint,
                        "symbol": normalized["symbol"],
                        "event_id": normalized["event_id"],
                        "event_revision": normalized["event_revision"],
                        "historical_claim_revision": normalized[
                            "historical_claim_revision"
                        ],
                        "analysis_lane": normalized["analysis_lane"],
                        "claim_fingerprint": normalized["claim_fingerprint"],
                        "observation_mode": str(row["mode"] or "production"),
                        "raw": dict(raw_event),
                    }
                )
            expected_digest = _proposal_digest(
                run_id=run,
                trade_date=str(row["trade_date"]),
                base_generation=base_generation,
                rules_fingerprint=rules_fingerprint,
                events=proposal_events,
                coverage_digest=str(row["coverage_digest"] or ""),
                coverage_passed=bool(int(row["coverage_passed"])),
                current_growth_isolated=True,
                causal_observer_capability=str(
                    row["causal_observer_capability"] or ""
                ),
                event_count=int(row["event_count"] or 0),
                digest_schema_version=str(
                    row["digest_schema_version"] or PROPOSAL_DIGEST_SCHEMA_VERSION
                ),
            )
            if str(row["proposal_digest"] or "") != expected_digest:
                raise LedgerIntegrityError("historical ledger proposal digest mismatch")
            now = _now()
            inserted = 0
            observations = 0
            for proposal, proposal_event in zip(proposals, proposal_events):
                identity = (str(proposal["rules_fingerprint"]), str(proposal["symbol"]), str(proposal["event_id"]))
                raw_event = proposal_event["raw"]
                event_revision = str(proposal["event_revision"])
                raw_json = str(proposal["raw_json"])
                # Check the immutable observation key *before* attempting the
                # insert.  INSERT OR IGNORE would otherwise silently discard
                # a changed raw payload under the same revision.
                previous_observation = connection.execute(
                    "SELECT raw_json FROM historical_event_observations "
                    "WHERE rules_fingerprint=? AND symbol=? AND event_id=? "
                    "AND event_revision=?",
                    (*identity, event_revision),
                ).fetchone()
                if previous_observation is not None:
                    if str(previous_observation["raw_json"]) != raw_json:
                        raise LedgerCollisionError(
                            f"raw revision collision: {identity}/{event_revision}"
                        )
                existing = connection.execute(
                    "SELECT * FROM historical_events WHERE rules_fingerprint=? AND symbol=? AND event_id=?",
                    identity,
                ).fetchone()
                if existing is None:
                    # A global event_id with a different symbol is a stable
                    # claim collision (the UNIQUE(rules_fp,event_id) guard is
                    # intentionally checked explicitly for a useful error).
                    by_id = connection.execute("SELECT * FROM historical_events WHERE rules_fingerprint=? AND event_id=?", (identity[0], identity[2])).fetchone()
                    if by_id is not None and str(by_id["symbol"]) != identity[1]:
                        raise LedgerCollisionError(f"stable claim collision: rules_fp/event_id={identity[0]}/{identity[2]}")
                    connection.execute(
                        "INSERT INTO historical_events(rules_fingerprint,symbol,event_id,event_revision,historical_claim_revision,analysis_lane,claim_fingerprint,name,base_level,target_level,bsp_code,bsp_family,side,event_time,event_price,first_observed_at,first_trade_date,first_observed_market_data_time,observation_mode,committed_run_id,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            *identity,
                            event_revision,
                            str(proposal["historical_claim_revision"] or "")
                            or historical_claim_revision(raw_event),
                            str(proposal["analysis_lane"]),
                            str(proposal["claim_fingerprint"]),
                            str(raw_event.get("name") or ""),
                            str(raw_event.get("base_level") or "").upper(),
                            str(raw_event.get("target_level") or "").upper(),
                            str(raw_event.get("bsp_code") or "").upper(),
                            str(raw_event.get("bsp_family") or ""),
                            str(raw_event.get("side") or "").lower(),
                            str(raw_event.get("event_time") or ""),
                            str(raw_event.get("event_price") or ""),
                            str(raw_event.get("first_observed_at") or now),
                            str(row["trade_date"]),
                            str(raw_event.get("market_data_time") or ""),
                            str(row["mode"] or "production"),
                            run,
                            raw_json,
                        ),
                    )
                    inserted += 1
                elif str(existing["claim_fingerprint"]) != str(proposal["claim_fingerprint"]):
                    raise LedgerCollisionError(f"stable claim collision: {identity}")
                elif (
                    str(existing["event_revision"]) == event_revision
                    and str(existing["raw_json"]) != raw_json
                ):
                    raise LedgerCollisionError(
                        f"raw revision collision: {identity}/{event_revision}"
                    )
                if previous_observation is None:
                    connection.execute(
                        "INSERT INTO historical_event_observations(rules_fingerprint,symbol,event_id,event_revision,observed_at,trade_date,run_id,raw_json) VALUES(?,?,?,?,?,?,?,?)",
                        (*identity, event_revision, now, str(row["trade_date"]), run, raw_json),
                    )
                    observations += 1
            new_generation = _new_generation(
                base_generation,
                run,
                str(row["proposal_digest"]),
            )
            while connection.execute(
                "SELECT 1 FROM committed_runs WHERE committed_generation=?",
                (new_generation,),
            ).fetchone() is not None:
                new_generation = _new_generation(
                    base_generation,
                    run,
                    str(row["proposal_digest"]),
                )
            # Bootstrap completion and generation advance are one transaction;
            # a crash cannot expose a complete baseline without its commit.
            if bootstrap_commit:
                if self._meta(connection, "bootstrap_complete") == "true":
                    raise LedgerIntegrityError("bootstrap is already complete")
                connection.execute(
                    "UPDATE ledger_meta SET value='true' WHERE key='bootstrap_complete'"
                )
            elif self._meta(connection, "bootstrap_complete") != "true":
                raise LedgerBootstrapRequired("historical ledger bootstrap is incomplete")
            old_generation = self._meta(connection, "generation")
            if old_generation != base_generation:
                raise LedgerGenerationMismatch(
                    f"generation changed during commit: expected {base_generation}, got {old_generation}"
                )
            updated = connection.execute(
                "UPDATE ledger_meta SET value=? WHERE key='generation' AND value=?",
                (new_generation, base_generation),
            ).rowcount
            if int(updated or 0) != 1:
                raise LedgerGenerationMismatch("generation compare-and-swap failed")
            updated_base = connection.execute(
                "UPDATE ledger_meta SET value=? WHERE key='base_generation' AND value=?",
                (new_generation, base_generation),
            ).rowcount
            if int(updated_base or 0) != 1:
                raise LedgerGenerationMismatch("base_generation compare-and-swap failed")
            connection.execute(
                "INSERT INTO committed_runs(run_id,base_generation,committed_generation,proposal_digest,committed_at) VALUES(?,?,?,?,?)",
                (run, base_generation, new_generation, str(row["proposal_digest"]), now),
            )
            allowed_terminal_statuses = "'PROPOSED','RECONCILED'"
            if _allow_abandoned:
                allowed_terminal_statuses += ",'ABANDONED'"
            connection.execute(
                f"UPDATE ledger_runs SET terminal_status='SUCCEEDED', delivery_state=?, committed_generation=?, committed_at=?, updated_at=? WHERE run_id=? AND terminal_status IN ({allowed_terminal_statuses})",
                (delivery or "SENT", new_generation, now, now, run),
            )
            if int(connection.execute("SELECT changes()").fetchone()[0] or 0) != 1:
                raise LedgerCollisionError("committed run transition was not exactly once")
        return {
            "ok": True,
            "status": "SUCCEEDED",
            "run_id": run,
            "event_count": inserted,
            "observation_count": observations,
            "base_generation": base_generation,
            "generation": new_generation,
            "committed_generation": new_generation,
            "idempotent": False,
        }

    commit_run = commit

    def recover_pending(self, *, older_than_seconds: int = 0) -> list[str]:
        """List only aged, deterministic ``PROPOSED`` runs.

        The timeout is evaluated against the durable UTC ``created_at``.  A
        delivery-uncertain run is never returned and is never auto-abandoned;
        it requires an explicit reconciliation decision.
        """
        try:
            age = max(0.0, float(older_than_seconds))
        except (TypeError, ValueError):
            raise LedgerIntegrityError("older_than_seconds must be numeric")
        cutoff = datetime.now(timezone.utc).timestamp() - age

        def _timestamp(value: Any) -> float:
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.timestamp()
            except (TypeError, ValueError, OverflowError):
                return 0.0

        connection = self._connect()
        try:
            return [
                str(row["run_id"])
                for row in connection.execute(
                    "SELECT run_id,created_at FROM ledger_runs WHERE terminal_status='PROPOSED' ORDER BY created_at"
                ).fetchall()
                if _timestamp(row["created_at"]) <= cutoff
            ]
        finally:
            connection.close()

    # The short API name is used by maintenance tooling and keeps the
    # timeout semantics visible at call sites.
    recover = recover_pending

    def _record_recovery_audit(
        self,
        connection: sqlite3.Connection,
        *,
        run_id: str,
        from_status: str,
        to_status: str,
        from_delivery_state: str,
        to_delivery_state: str,
        reason: str,
        audit_type: str = "STATE_TRANSITION",
        proof_digest: str = "",
        replacement_run_id: str = "",
        replacement_generation: str = "",
        resolution: str = "",
    ) -> None:
        connection.execute(
            "INSERT INTO ledger_recovery_audit(run_id,from_status,to_status,from_delivery_state,to_delivery_state,reason,created_at,audit_type,proof_digest,replacement_run_id,replacement_generation,resolution) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(run_id),
                str(from_status),
                str(to_status),
                str(from_delivery_state),
                str(to_delivery_state),
                str(reason),
                _now(),
                str(audit_type or "STATE_TRANSITION"),
                str(proof_digest or ""),
                str(replacement_run_id or ""),
                str(replacement_generation or ""),
                str(resolution or ""),
            ),
        )

    def abandon(self, run_id: str, *, reason: str) -> dict[str, Any]:
        """Explicitly abandon a deterministic failed proposal.

        This is intentionally separate from ``recover_pending``.  A
        ``DELIVERY_UNCERTAIN`` run cannot be abandoned through this method.
        """

        if not str(reason or "").strip():
            raise LedgerIntegrityError("abandon requires a reason")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT terminal_status,delivery_state FROM ledger_runs WHERE run_id=?",
                (str(run_id),),
            ).fetchone()
            if row is None:
                raise HistoricalLedgerError(f"unknown historical ledger run: {run_id}")
            old_status = str(row["terminal_status"] or "")
            old_delivery = str(row["delivery_state"] or "")
            if old_status != "PROPOSED":
                raise LedgerTerminalStateError(
                    f"only PROPOSED deterministic runs can be abandoned: {run_id}"
                )
            if old_delivery in _UNCERTAIN_DELIVERY:
                raise LedgerTerminalStateError(
                    "delivery uncertain requires explicit reconciliation"
                )
            updated = connection.execute(
                "UPDATE ledger_runs SET terminal_status='ABANDONED',delivery_state='ABANDONED',updated_at=? WHERE run_id=? AND terminal_status='PROPOSED'",
                (_now(), str(run_id)),
            ).rowcount
            if int(updated or 0) != 1:
                raise LedgerTerminalStateError("proposal state changed during abandon")
            self._record_recovery_audit(
                connection,
                run_id=str(run_id),
                from_status=old_status,
                to_status="ABANDONED",
                from_delivery_state=old_delivery,
                to_delivery_state="ABANDONED",
                reason=reason,
            )
        return {"ok": True, "run_id": str(run_id), "status": "ABANDONED"}

    def mark_delivery_uncertain(self, run_id: str, *, reason: str) -> dict[str, Any]:
        """Persist an ambiguous delivery outcome without committing data."""

        if not str(reason or "").strip():
            raise LedgerIntegrityError("delivery uncertainty requires a reason")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT terminal_status,delivery_state FROM ledger_runs WHERE run_id=?",
                (str(run_id),),
            ).fetchone()
            if row is None:
                raise HistoricalLedgerError(f"unknown historical ledger run: {run_id}")
            old_status = str(row["terminal_status"] or "")
            old_delivery = str(row["delivery_state"] or "")
            if old_status not in {"PROPOSED", "DELIVERY_UNCERTAIN"}:
                raise LedgerTerminalStateError("run is not pending delivery reconciliation")
            if old_status == "DELIVERY_UNCERTAIN":
                return {"ok": True, "run_id": str(run_id), "status": old_status, "idempotent": True}
            connection.execute(
                "UPDATE ledger_runs SET terminal_status='DELIVERY_UNCERTAIN',delivery_state='DELIVERY_UNCERTAIN',updated_at=? WHERE run_id=? AND terminal_status='PROPOSED'",
                (_now(), str(run_id)),
            )
            self._record_recovery_audit(
                connection,
                run_id=str(run_id),
                from_status=old_status,
                to_status="DELIVERY_UNCERTAIN",
                from_delivery_state=old_delivery,
                to_delivery_state="DELIVERY_UNCERTAIN",
                reason=reason,
            )
        return {"ok": True, "run_id": str(run_id), "status": "DELIVERY_UNCERTAIN"}

    def reconcile_delivery(
        self,
        run_id: str,
        *,
        delivered: bool,
        reason: str,
    ) -> dict[str, Any]:
        """Explicitly resolve an uncertain delivery; never commits implicitly."""

        if not str(reason or "").strip():
            raise LedgerIntegrityError("delivery reconciliation requires a reason")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT terminal_status,delivery_state FROM ledger_runs WHERE run_id=?",
                (str(run_id),),
            ).fetchone()
            if row is None:
                raise HistoricalLedgerError(f"unknown historical ledger run: {run_id}")
            old_status = str(row["terminal_status"] or "")
            old_delivery = str(row["delivery_state"] or "")
            if old_status != "DELIVERY_UNCERTAIN":
                raise LedgerTerminalStateError(
                    "only DELIVERY_UNCERTAIN runs can be reconciled"
                )
            if delivered:
                new_status, new_delivery = "RECONCILED", "RECONCILED_SENT"
            else:
                new_status, new_delivery = "ABANDONED", "RECONCILED_NOT_SENT"
            connection.execute(
                "UPDATE ledger_runs SET terminal_status=?,delivery_state=?,updated_at=? WHERE run_id=? AND terminal_status='DELIVERY_UNCERTAIN'",
                (new_status, new_delivery, _now(), str(run_id)),
            )
            self._record_recovery_audit(
                connection,
                run_id=str(run_id),
                from_status=old_status,
                to_status=new_status,
                from_delivery_state=old_delivery,
                to_delivery_state=new_delivery,
                reason=reason,
            )
        return {"ok": True, "run_id": str(run_id), "status": new_status, "delivery_state": new_delivery}

    reconcile = reconcile_delivery


    def _validate_late_delivery_proof(
        self,
        row: sqlite3.Row,
        proof: Mapping[str, Any],
        *,
        hmac_key: Any,
    ) -> str:
        """Validate and authenticate an immutable late-delivery proof.

        A normal JSON mapping, an ordinary SHA digest, or a provider ack
        without a valid token-derived HMAC is never authorization evidence.
        """

        if not isinstance(proof, Mapping):
            raise LedgerIntegrityError("late delivery repair requires a structured provider proof")
        if not isinstance(hmac_key, (bytes, bytearray, memoryview)) or not bytes(hmac_key):
            raise LedgerIntegrityError("late delivery proof HMAC key is unavailable")
        mac_key = bytes(hmac_key)
        expected_key_id = receipt_hmac_key_id(mac_key)
        stored_key_id = str(row["provider_key_id"] or "").strip()
        stored_chat_hash = str(row["provider_chat_hash"] or "").strip()
        if not stored_key_id or not stored_chat_hash:
            raise LedgerIntegrityError("historical ledger run provider trust root is not immutable")
        if stored_key_id == NO_SEND_PROVIDER_KEY_ID:
            raise LedgerIntegrityError("late delivery proof is forbidden for an explicit no-send run")
        if stored_key_id != expected_key_id:
            raise LedgerIntegrityError("late delivery proof key does not match immutable ledger trust root")
        if str(proof.get("proof_key_id") or "") != stored_key_id:
            raise LedgerIntegrityError("late delivery proof key id does not match immutable ledger run")
        supplied_signature = str(proof.get("proof_signature") or "")
        if not supplied_signature or not hmac.compare_digest(
            supplied_signature,
            sign_late_delivery_proof(proof, mac_key),
        ):
            raise LedgerIntegrityError("late delivery proof signature is invalid")
        run_id = str(row["run_id"] or "")
        expected = {
            "run_id": run_id,
            "trade_date": str(row["trade_date"] or ""),
            "base_generation": str(row["base_generation"] or ""),
            "proposal_digest": str(row["proposal_digest"] or ""),
            "path": str(self.path.resolve()),
            "kind": str(row["delivery_kind"] or DEFAULT_DELIVERY_KIND),
            "provider_key_id": stored_key_id,
            "provider_chat_hash": stored_chat_hash,
        }
        stored_path = str(row["ledger_path"] or "").strip()
        if not stored_path or stored_path != expected["path"]:
            raise LedgerIntegrityError("historical ledger run path is not immutable/canonical")
        for field, value in expected.items():
            if str(proof.get(field) or "").strip() != value:
                raise LedgerIntegrityError(f"late delivery proof {field} does not match immutable ledger run")
        report_sha = str(proof.get("report_sha256") or "").strip()
        message_sha = str(proof.get("message_sha256") or "").strip()
        digest = str(proof.get("canonical_reports_digest") or "").strip()
        chat_hash = str(proof.get("chat_hash") or "").strip()
        if not report_sha or message_sha != report_sha or not digest or not chat_hash:
            raise LedgerIntegrityError("late delivery proof report/chat identity is incomplete")
        keys = proof.get("receipt_keys")
        chunks = proof.get("receipt_chunks")
        receipts = proof.get("provider_receipts")
        legacy_receipts = proof.get("provider_ack")
        if receipts is None:
            receipts = legacy_receipts
        elif legacy_receipts is not None and _canonical(receipts) != _canonical(legacy_receipts):
            raise LedgerIntegrityError("late delivery proof provider receipt aliases conflict")
        normalized_keys = [str(item).strip() for item in keys] if isinstance(keys, list) else []
        if (
            not isinstance(keys, list)
            or not keys
            or any(not item for item in normalized_keys)
            or len(set(normalized_keys)) != len(keys)
        ):
            raise LedgerIntegrityError("late delivery proof receipt_keys are invalid")
        if not isinstance(chunks, list) or len(chunks) != len(keys):
            raise LedgerIntegrityError("late delivery proof receipt_chunks are invalid")
        if not isinstance(receipts, list) or len(receipts) != len(keys):
            raise LedgerIntegrityError("late delivery proof provider receipts are invalid")
        chunk_by_key: dict[str, Mapping[str, Any]] = {}
        receipt_by_key: dict[str, Mapping[str, Any]] = {}
        for expected_index, item in enumerate(chunks):
            if not isinstance(item, Mapping):
                raise LedgerIntegrityError("late delivery proof chunk entry is malformed")
            key_value = str(item.get("delivery_key") or "").strip()
            if not key_value or key_value in chunk_by_key:
                raise LedgerIntegrityError("late delivery proof chunk keys are duplicated or missing")
            if key_value != normalized_keys[expected_index]:
                raise LedgerIntegrityError("late delivery proof receipt chunk order does not match receipt_keys")
            raw_index = item.get("chunk_index")
            try:
                index = int(raw_index)
            except (TypeError, ValueError) as exc:
                raise LedgerIntegrityError("late delivery proof chunk index is invalid") from exc
            if (
                isinstance(raw_index, bool)
                or str(raw_index).strip() != str(index)
                or index != expected_index
            ):
                raise LedgerIntegrityError("late delivery proof receipt chunk order is invalid")
            chunk_by_key[key_value] = item
        for expected_index, item in enumerate(receipts):
            if not isinstance(item, Mapping):
                raise LedgerIntegrityError("late delivery proof provider receipt is malformed")
            key_value = str(item.get("delivery_key") or "").strip()
            if not key_value or key_value in receipt_by_key:
                raise LedgerIntegrityError("late delivery proof provider receipt keys are duplicated or missing")
            if key_value != normalized_keys[expected_index]:
                raise LedgerIntegrityError("late delivery proof provider receipt order does not match receipt_keys")
            raw_index = item.get("chunk_index")
            try:
                index = int(raw_index)
            except (TypeError, ValueError) as exc:
                raise LedgerIntegrityError("late delivery proof provider receipt index is invalid") from exc
            if (
                isinstance(raw_index, bool)
                or str(raw_index).strip() != str(index)
                or index != expected_index
            ):
                raise LedgerIntegrityError("late delivery proof provider receipt order is invalid")
            receipt_by_key[key_value] = item
        expected_keys = set(normalized_keys)
        if set(chunk_by_key) != expected_keys or set(receipt_by_key) != expected_keys:
            raise LedgerIntegrityError("late delivery proof chunk/receipt key sets do not match")
        seen_indices: set[int] = set()
        for delivery_key in sorted(expected_keys):
            chunk = chunk_by_key[delivery_key]
            receipt = receipt_by_key[delivery_key]
            if str(chunk.get("delivery_key") or "").strip() != delivery_key:
                raise LedgerIntegrityError("late delivery proof chunk key mismatch")
            raw_index = chunk.get("chunk_index")
            try:
                index = int(raw_index)
            except (TypeError, ValueError) as exc:
                raise LedgerIntegrityError("late delivery proof chunk index is invalid") from exc
            if isinstance(raw_index, bool) or str(raw_index).strip() != str(index):
                raise LedgerIntegrityError("late delivery proof chunk index is not strict")
            chunk_sha = str(chunk.get("chunk_sha256") or "").strip()
            expected_plaintext_sha = str(chunk.get("expected_plaintext_sha256") or "").strip()
            if index in seen_indices or not chunk_sha or not expected_plaintext_sha:
                raise LedgerIntegrityError("late delivery proof chunk hash/index is invalid")
            expected_key = hashlib.sha256(
                _canonical(
                    {
                        "trade_date": expected["trade_date"],
                        "chunk_index": index,
                        "chat_hash": chat_hash,
                        "kind": expected["kind"],
                        "canonical_reports_digest": digest,
                    }
                ).encode("utf-8")
            ).hexdigest()
            if delivery_key != expected_key:
                raise LedgerIntegrityError("late delivery proof key is not bound to report identity")
            seen_indices.add(index)
            provider = str(receipt.get("provider") or "").strip().lower()
            if provider != "telegram":
                raise LedgerIntegrityError("late delivery proof provider is not Telegram")
            message_id = receipt.get("message_id")
            if isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
                raise LedgerIntegrityError("late delivery proof provider message_id is invalid")
            provider_chat_hash = str(receipt.get("provider_chat_hash") or "").strip()
            provider_text_sha256 = str(receipt.get("provider_text_sha256") or "").strip()
            receipt_expected_plaintext_sha = str(
                receipt.get("expected_plaintext_sha256") or ""
            ).strip()
            provider_signature = str(receipt.get("provider_signature") or "").strip()
            provider_key_id = str(receipt.get("provider_key_id") or "").strip()
            if (
                provider_chat_hash != chat_hash
                or provider_text_sha256 != receipt_expected_plaintext_sha
                or receipt_expected_plaintext_sha != expected_plaintext_sha
            ):
                raise LedgerIntegrityError("late delivery proof provider identity/hash mismatch")
            if provider_key_id != expected_key_id or not provider_signature:
                raise LedgerIntegrityError("late delivery proof provider signature/key id is invalid")
            for field, value in {
                "trade_date": expected["trade_date"],
                "run_id": run_id,
                "delivery_key": delivery_key,
                "chunk_index": index,
                "chunk_sha256": chunk_sha,
                "expected_plaintext_sha256": expected_plaintext_sha,
                "report_sha256": report_sha,
                "chat_hash": chat_hash,
                "kind": expected["kind"],
                "canonical_reports_digest": digest,
            }.items():
                actual_receipt_value = receipt.get(field)
                if actual_receipt_value is None:
                    actual_receipt_value = ""
                if str(actual_receipt_value) != str(value):
                    raise LedgerIntegrityError(f"late delivery proof provider binding mismatch: {field}")
            envelope = canonical_receipt_envelope(
                trade_date=expected["trade_date"],
                run_id=run_id,
                delivery_key=delivery_key,
                chunk_index=index,
                chunk_sha256=chunk_sha,
                report_sha256=report_sha,
                chat_hash=chat_hash,
                kind=expected["kind"],
                canonical_reports_digest=digest,
                message_id=message_id,
                provider_chat_hash=provider_chat_hash,
                provider_text_sha256=provider_text_sha256,
                expected_plaintext_sha256=expected_plaintext_sha,
            )
            if not verify_receipt_signature(envelope, provider_signature, mac_key):
                raise LedgerIntegrityError("late delivery proof provider receipt signature is invalid")
        if seen_indices != set(range(len(keys))):
            raise LedgerIntegrityError("late delivery proof chunk indices are not contiguous")
        body = _late_delivery_proof_body(proof)
        computed = _sha(body)
        supplied = str(proof.get("proof_digest") or "").strip()
        if supplied and supplied != computed:
            raise LedgerIntegrityError("late delivery proof digest mismatch")
        return computed

    @staticmethod
    def _observation_signature(connection: sqlite3.Connection, run_id: str) -> str:
        rows = connection.execute(
            "SELECT rules_fingerprint,symbol,event_id,event_revision,raw_json "
            "FROM ledger_event_proposals WHERE run_id=? ORDER BY rules_fingerprint,symbol,event_id,event_revision",
            (str(run_id),),
        ).fetchall()
        return _sha([dict(row) for row in rows])

    def reconcile_abandoned_sent_and_commit(
        self,
        run_id: str,
        *,
        proof: Mapping[str, Any] | None,
        hmac_key: Any = None,
        provider_hmac_key: Any = None,
    ) -> dict[str, Any]:
        """Atomically reconcile a late SENT receipt and commit the run.

        No intermediate ``RECONCILED`` row is exposed.  If the generation has
        already advanced, the abandoned run remains terminal and receives one
        idempotent ``LATE_DELIVERY_AFTER_GENERATION_ADVANCE`` audit instead of
        being revived or causing a retry loop.
        """

        run = str(run_id or "").strip()
        with self._transaction() as connection:
            row = connection.execute("SELECT * FROM ledger_runs WHERE run_id=?", (run,)).fetchone()
            if row is None:
                raise HistoricalLedgerError(f"unknown historical ledger run: {run}")
            proof_digest = self._validate_late_delivery_proof(
                row,
                proof or {},
                hmac_key=hmac_key if hmac_key is not None else provider_hmac_key,
            )
            status = str(row["terminal_status"] or "").upper()
            if status == _TERMINAL_SUCCESS:
                return {"ok": True, "run_id": run, "status": "SUCCEEDED", "idempotent": True, "proof_digest": proof_digest}
            if status != "ABANDONED":
                raise LedgerTerminalStateError("late provider proof can only reconcile an ABANDONED run")
            base_generation = str(row["base_generation"] or "").strip()
            current_generation = str(self._meta(connection, "generation") or "").strip()
            if current_generation == base_generation:
                self._record_recovery_audit(
                    connection,
                    run_id=run,
                    from_status="ABANDONED",
                    to_status="SUCCEEDED",
                    from_delivery_state="ABANDONED",
                    to_delivery_state="SENT",
                    reason="late provider SENT receipt atomically reconciled and committed",
                    audit_type="LATE_DELIVERY_ATOMIC_COMMIT",
                    proof_digest=proof_digest,
                    resolution="COMMITTED",
                )
                result = self.commit(
                    run_id=run,
                    terminal_status="SUCCEEDED",
                    delivery_state="SENT",
                    coverage_passed=True,
                    _connection=connection,
                    _allow_abandoned=True,
                )
                result["proof_digest"] = proof_digest
                result["atomic_late_delivery"] = True
                return result

            replacement = connection.execute(
                "SELECT c.run_id,c.committed_generation,l.proposal_digest "
                "FROM committed_runs c JOIN ledger_runs l ON l.run_id=c.run_id "
                "WHERE c.base_generation=? ORDER BY c.committed_at LIMIT 1",
                (base_generation,),
            ).fetchone()
            replacement_run = str(replacement["run_id"] or "") if replacement is not None else ""
            replacement_generation = str(replacement["committed_generation"] or "") if replacement is not None else current_generation
            same_observations = bool(
                replacement is not None
                and self._observation_signature(connection, run)
                == self._observation_signature(connection, replacement_run)
            )
            resolution = "RESOLVED_NO_ADVANCE" if same_observations else "MANUAL_REQUIRED"
            existing_audit = connection.execute(
                "SELECT * FROM ledger_recovery_audit WHERE run_id=? AND audit_type='LATE_DELIVERY_AFTER_GENERATION_ADVANCE' AND proof_digest=?",
                (run, proof_digest),
            ).fetchone()
            if existing_audit is not None:
                return {
                    "ok": True,
                    "run_id": run,
                    "status": "ABANDONED",
                    "terminal": "LATE_DELIVERY_AFTER_GENERATION_ADVANCE",
                    "resolution": str(existing_audit["resolution"] or resolution),
                    "replacement_run_id": str(existing_audit["replacement_run_id"] or replacement_run),
                    "replacement_generation": str(existing_audit["replacement_generation"] or replacement_generation),
                    "proof_digest": proof_digest,
                    "idempotent": True,
                }
            self._record_recovery_audit(
                connection,
                run_id=run,
                from_status="ABANDONED",
                to_status="ABANDONED",
                from_delivery_state="ABANDONED",
                to_delivery_state="ABANDONED",
                reason="late SENT arrived after ledger generation advanced",
                audit_type="LATE_DELIVERY_AFTER_GENERATION_ADVANCE",
                proof_digest=proof_digest,
                replacement_run_id=replacement_run,
                replacement_generation=replacement_generation,
                resolution=resolution,
            )
            return {
                "ok": True,
                "run_id": run,
                "status": "ABANDONED",
                "terminal": "LATE_DELIVERY_AFTER_GENERATION_ADVANCE",
                "resolution": resolution,
                "replacement_run_id": replacement_run,
                "replacement_generation": replacement_generation,
                "proof_digest": proof_digest,
                "idempotent": False,
            }

    def record_late_delivery_proof_failure(
        self,
        run_id: str,
        *,
        reason: str,
        proof_digest: str = "",
    ) -> dict[str, Any]:
        """Move an abandoned run to recoverable uncertainty and audit failure.

        A strict sidecar receipt that cannot pass the ledger's independent
        HMAC/proof re-check must never be silently ignored.  Keeping the row
        in DELIVERY_UNCERTAIN permits a later invocation with the correct
        token/proof to reconcile it without sending another message.
        """

        if not str(reason or "").strip():
            raise LedgerIntegrityError("late delivery proof failure requires a reason")
        run = str(run_id or "").strip()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT terminal_status,delivery_state FROM ledger_runs WHERE run_id=?",
                (run,),
            ).fetchone()
            if row is None:
                raise HistoricalLedgerError(f"unknown historical ledger run: {run}")
            old_status = str(row["terminal_status"] or "")
            old_delivery = str(row["delivery_state"] or "")
            if old_status not in {"ABANDONED", "DELIVERY_UNCERTAIN"}:
                raise LedgerTerminalStateError("late proof failure requires an abandoned or uncertain run")
            existing = connection.execute(
                "SELECT * FROM ledger_recovery_audit WHERE run_id=? AND audit_type='LATE_DELIVERY_PROOF_REJECTED' AND proof_digest=?",
                (run, str(proof_digest or "")),
            ).fetchone()
            if existing is not None:
                return {
                    "ok": True,
                    "run_id": run,
                    "status": str(existing["to_status"] or "DELIVERY_UNCERTAIN"),
                    "audit_type": "LATE_DELIVERY_PROOF_REJECTED",
                    "proof_digest": str(proof_digest or ""),
                    "idempotent": True,
                }
            if old_status == "ABANDONED":
                updated = connection.execute(
                    "UPDATE ledger_runs SET terminal_status='DELIVERY_UNCERTAIN',delivery_state='DELIVERY_UNCERTAIN',updated_at=? WHERE run_id=? AND terminal_status='ABANDONED'",
                    (_now(), run),
                ).rowcount
                if int(updated or 0) != 1:
                    raise LedgerTerminalStateError("late proof failure transition raced with another recovery")
            self._record_recovery_audit(
                connection,
                run_id=run,
                from_status=old_status,
                to_status="DELIVERY_UNCERTAIN",
                from_delivery_state=old_delivery,
                to_delivery_state="DELIVERY_UNCERTAIN",
                reason=str(reason),
                audit_type="LATE_DELIVERY_PROOF_REJECTED",
                proof_digest=str(proof_digest or ""),
                resolution="RETRY_WITH_VALID_SIGNED_PROOF",
            )
            return {
                "ok": True,
                "run_id": run,
                "status": "DELIVERY_UNCERTAIN",
                "audit_type": "LATE_DELIVERY_PROOF_REJECTED",
                "proof_digest": str(proof_digest or ""),
                "idempotent": False,
            }

    def repair_abandoned_delivery(
        self,
        run_id: str,
        *,
        proof: Mapping[str, Any] | None = None,
        reason: str | None = None,
        hmac_key: Any = None,
        provider_hmac_key: Any = None,
    ) -> dict[str, Any]:
        """Compatibility wrapper that refuses reason-only repairs."""

        if not isinstance(proof, Mapping):
            raise LedgerIntegrityError("abandoned delivery repair requires provider proof; reason alone is not accepted")
        return self.reconcile_abandoned_sent_and_commit(
            run_id,
            proof=proof,
            hmac_key=hmac_key if hmac_key is not None else provider_hmac_key,
        )

    def recover_successful(
        self,
        run_ids: Iterable[str],
        *,
        delivery_state: str = "SENT",
    ) -> list[dict[str, Any]]:
        """Commit terminal-success proposals left by a supervisor crash."""
        recovered: list[dict[str, Any]] = []
        for run_id in run_ids:
            row = self.run(str(run_id))
            if row is None or str(row.get("terminal_status") or "").upper() == "ABANDONED":
                continue
            recovered.append(
                self.commit(
                    run_id=str(run_id),
                    terminal_status="SUCCEEDED",
                    delivery_state=delivery_state,
                    coverage_passed=True,
                )
            )
        return recovered

    def read_events(self, *, rules_fingerprint: str | None = None, symbol: str | None = None) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if rules_fingerprint:
                clauses.append("rules_fingerprint=?")
                params.append(str(rules_fingerprint))
            if symbol:
                clauses.append("symbol=?")
                params.append(str(symbol).strip().upper())
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = connection.execute("SELECT * FROM historical_events" + where + " ORDER BY first_observed_at,symbol,event_id", params).fetchall()
            result: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                try:
                    item["raw"] = json.loads(str(item.pop("raw_json")))
                except (TypeError, ValueError, json.JSONDecodeError):
                    raise LedgerIntegrityError(f"invalid raw_json for {row['event_id']}")
                result.append(item)
            return result
        finally:
            connection.close()

    def integrity_check(self) -> dict[str, Any]:
        connection = self._connect()
        try:
            if self._meta(connection, "bootstrap_complete") == "true":
                self._assert_runtime_integrity(
                    connection,
                    base_generation=str(
                        self._meta(connection, "generation")
                        or self._meta(connection, "base_generation")
                        or ""
                    ),
                    rules_fingerprint=str(self._meta(connection, "rules_fingerprint") or ""),
                    allow_bootstrap_incomplete=False,
                )
            result = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
            foreign = [str(row[3]) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]
            payload = {"ok": result.lower() == "ok" and not foreign, "integrity_check": result, "foreign_key_errors": foreign, "journal_mode": "WAL", "synchronous": "FULL"}
            if not payload["ok"]:
                raise LedgerIntegrityError(_json(payload))
            return payload
        finally:
            connection.close()

    def run(self, run_id: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM ledger_runs WHERE run_id=?", (str(run_id),)).fetchone()
            if row is None:
                return None
            result = dict(row)
            # Stable aliases keep the immutable recovery identity explicit to
            # callers without duplicating database columns.
            result.setdefault("path", result.get("ledger_path", ""))
            result.setdefault("kind", result.get("delivery_kind", DEFAULT_DELIVERY_KIND))
            return result
        finally:
            connection.close()

    def recovery_audit(self, run_id: str | None = None) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if run_id:
                rows = connection.execute(
                    "SELECT * FROM ledger_recovery_audit WHERE run_id=? ORDER BY audit_id",
                    (str(run_id),),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM ledger_recovery_audit ORDER BY audit_id"
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()


HistoricalLedgerStore = HistoricalLedger


def load_ledger_snapshot(
    path: str | Path,
    *,
    rules_fingerprint: str | None = None,
    symbol: str | None = None,
) -> list[dict[str, Any]]:
    """Read an immutable history snapshot for report construction."""
    return HistoricalLedger(path).read_events(
        rules_fingerprint=rules_fingerprint,
        symbol=symbol,
    )


def build_historical_ledger_payload(
    scan: Mapping[str, Any],
    *,
    trade_date: str,
    run_id: str,
    base_generation: str,
    rules_fingerprint: str,
    mode: str = "production",
    bootstrap: bool = False,
) -> dict[str, Any]:
    """Build a child-owned proposal without touching the durable ledger.

    Only ``historical_morphology_events`` enter the payload.  Current-growth
    events and causal anchors are checked for identity overlap and rejected,
    rather than silently merged into history.
    """
    coverage = dict(scan.get("coverage") or {})
    gate = dict(scan.get("coverage_gate") or {})
    coverage_passed = scan.get("publishable") is True and (
        not gate or gate.get("passed") is True
    )
    if not coverage_passed:
        raise LedgerCoverageError("scan coverage gate is not publishable")
    historical: list[dict[str, Any]] = []
    current_ids: set[tuple[str, str]] = set()
    scan_results = scan.get("results") or []
    if not isinstance(scan_results, Sequence) or isinstance(scan_results, (str, bytes, bytearray)):
        raise LedgerIntegrityError("historical ledger scan results must be a list")
    for result in scan_results:
        if not isinstance(result, Mapping):
            raise LedgerIntegrityError("historical ledger scan result shape is invalid")
        for raw in result.get("current_growth_events") or []:
            if isinstance(raw, Mapping) and str(raw.get("event_id") or "").strip():
                current_ids.add(
                    (
                        str(raw.get("symbol") or result.get("symbol") or "").strip().upper(),
                        str(raw.get("event_id") or "").strip(),
                    )
                )
    for result in scan_results:
        if not isinstance(result, Mapping):
            raise LedgerIntegrityError("historical ledger scan result shape is invalid")
        result_trade_date = str(result.get("trade_date") or "").strip()
        requested_trade_date = str(result.get("requested_trade_date") or "").strip()
        for field_name, value in (("trade_date", result_trade_date), ("requested_trade_date", requested_trade_date)):
            if value and value != str(trade_date):
                raise LedgerIntegrityError(
                    f"historical ledger result {field_name} must equal trade_date"
                )
        if result.get("ok") is not True and result.get("historical_morphology_events"):
            raise LedgerIntegrityError(
                "historical ledger builder accepts observations only from result.ok=True"
            )
        raw_events = result.get("historical_morphology_events") or []
        if not isinstance(raw_events, Sequence) or isinstance(raw_events, (str, bytes, bytearray)):
            raise LedgerIntegrityError("historical morphology events must be a list")
        for raw in raw_events:
            if not isinstance(raw, Mapping):
                raise LedgerIntegrityError("historical morphology event shape is invalid")
            if result.get("ok") is not True:
                raise LedgerIntegrityError(
                    "historical ledger builder accepts observations only from result.ok=True"
                )
            event = dict(raw)
            result_symbol = str(result.get("symbol") or "").strip().upper()
            raw_symbol = str(event.get("symbol") or "").strip().upper()
            if result_symbol and raw_symbol and result_symbol != raw_symbol:
                raise LedgerIntegrityError("historical observation symbol mismatch")
            if not raw_symbol and result_symbol:
                event["symbol"] = result_symbol
            elif not raw_symbol:
                raise LedgerIntegrityError("historical observation symbol is required")
            market_data_date = str(result.get("market_data_date") or "").strip()
            market_data_time = str(result.get("market_data_time") or "").strip()
            if not market_data_date or not market_data_time:
                raise LedgerIntegrityError(
                    "historical observation requires result market_data_date/time"
                )
            if market_data_date != str(trade_date):
                raise LedgerIntegrityError(
                    "historical observation result market_data_date must equal trade_date"
                )
            raw_market_date = str(event.get("market_data_date") or "").strip()
            raw_market_time = str(event.get("market_data_time") or "").strip()
            if raw_market_date != market_data_date or raw_market_time != market_data_time:
                raise LedgerIntegrityError(
                    "historical observation raw market fields must match result exactly"
                )
            raw_trade_date = str(event.get("trade_date") or "").strip()
            if raw_trade_date and raw_trade_date != market_data_date:
                raise LedgerIntegrityError("historical observation raw trade_date mismatch")
            event["market_data_date"] = raw_market_date
            event["market_data_time"] = raw_market_time
            if raw_trade_date:
                event["trade_date"] = raw_trade_date
            event["first_observed_trade_date"] = str(
                event.get("first_observed_trade_date") or market_data_date
            )
            event["first_observed_at"] = str(
                event.get("first_observed_at") or market_data_time
            )
            event["first_observed_market_data_time"] = str(
                event.get("first_observed_market_data_time") or market_data_time
            )
            if (
                str(event.get("symbol") or "").strip().upper(),
                str(event.get("event_id") or "").strip(),
            ) in current_ids:
                raise LedgerCollisionError(
                    "historical/current event identity overlap: " + str(event.get("event_id"))
                )
            event["analysis_lane"] = str(event.get("analysis_lane") or "historical_morphology")
            # Reject contradictory lane metadata while retaining compatibility
            # with early fixtures that omitted the optional morphology block.
            validate_historical_observation(
                event,
                trade_date=trade_date,
                market_data_date=market_data_date,
                strict=True,
            )
            historical.append(event)
    normalized = [
        normalize_historical_event(
            event,
            rules_fingerprint=rules_fingerprint,
            bootstrap=mode == LEDGER_MODE or bootstrap,
        )
        for event in historical
    ]
    proposal_events = [
        {
            "rules_fingerprint": item["rules_fingerprint"],
            "symbol": item["symbol"],
            "event_id": item["event_id"],
            "event_revision": item["event_revision"],
            "historical_claim_revision": item["historical_claim_revision"],
            "analysis_lane": item["analysis_lane"],
            "claim_fingerprint": item["claim_fingerprint"],
            "observation_mode": (
                "retrospective_bootstrap"
                if mode == LEDGER_MODE or bootstrap
                else "production"
            ),
            "raw": item["raw"],
        }
        for item in normalized
    ]
    semantic_results = [dict(item) for item in scan_results]
    scan_results_digest = _sha(semantic_results)
    coverage_digest = coverage_digest_for_components(
        coverage=coverage,
        coverage_gate=gate,
        publishable=scan.get("publishable") is True,
        scan_results_digest=scan_results_digest,
        current_growth_isolated=True,
    )
    capability = str(coverage.get("causal_observer_capability") or "disabled")
    digest_schema_version = PROPOSAL_DIGEST_SCHEMA_VERSION
    proposal_digest = _proposal_digest(
        run_id=str(run_id),
        trade_date=str(trade_date),
        base_generation=str(base_generation),
        rules_fingerprint=str(rules_fingerprint),
        events=proposal_events,
        coverage_digest=coverage_digest,
        coverage_passed=bool(coverage_passed),
        current_growth_isolated=True,
        causal_observer_capability=capability,
        event_count=len(normalized),
        digest_schema_version=digest_schema_version,
    )
    return {
        "schema_version": SCHEMA_VERSION + "_proposal",
        "digest_schema_version": digest_schema_version,
        "run_id": str(run_id),
        "trade_date": str(trade_date),
        "mode": LEDGER_MODE if mode == LEDGER_MODE or bootstrap else "production",
        "base_generation": str(base_generation),
        "rules_fingerprint": str(rules_fingerprint),
        "coverage_passed": bool(coverage_passed),
        "causal_observer_capability": capability,
        "coverage_digest": coverage_digest,
        "coverage_snapshot": coverage,
        "coverage_gate": gate,
        "scan_results_digest": scan_results_digest,
        "current_growth_isolated": True,
        "events": [
            {**event, "claim": item["claim"]}
            for event, item in zip(proposal_events, normalized)
        ],
        "event_count": len(normalized),
        "proposal_digest": proposal_digest,
        "semantic_digest": proposal_digest,
    }


# Plan-facing names.  Keep these thin wrappers rather than a second ledger
# implementation so child/supervisor and maintenance tooling share exactly
# the same normalization and transaction semantics.
build_ledger_proposal = build_historical_ledger_payload


def validate_ledger_proposal(
    proposal: Mapping[str, Any],
    *,
    base_generation: str | None = None,
    rules_fingerprint: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    if not isinstance(proposal, Mapping):
        raise LedgerIntegrityError("ledger proposal must be an object")
    if str(proposal.get("schema_version") or "") != SCHEMA_VERSION + "_proposal":
        raise LedgerIntegrityError("ledger proposal schema mismatch")
    if proposal.get("coverage_passed") is not True or proposal.get("current_growth_isolated") is not True:
        raise LedgerCoverageError("ledger proposal coverage/isolation gate failed")
    if base_generation is not None and str(proposal.get("base_generation") or "") != str(base_generation):
        raise LedgerGenerationMismatch("ledger proposal base_generation mismatch")
    if rules_fingerprint is not None and str(proposal.get("rules_fingerprint") or "") != str(rules_fingerprint):
        raise LedgerGenerationMismatch("ledger proposal rules_fingerprint mismatch")
    if mode is not None and str(proposal.get("mode") or "") != str(mode):
        raise LedgerBootstrapRequired("ledger proposal mode mismatch")
    digest_schema_version = str(proposal.get("digest_schema_version") or "")
    if digest_schema_version != PROPOSAL_DIGEST_SCHEMA_VERSION:
        raise LedgerIntegrityError("ledger proposal digest schema mismatch")
    coverage_digest = str(proposal.get("coverage_digest") or "").strip()
    if not coverage_digest:
        raise LedgerIntegrityError("ledger proposal coverage digest is required")
    coverage_snapshot = proposal.get("coverage_snapshot")
    coverage_gate = proposal.get("coverage_gate")
    scan_results_digest = str(proposal.get("scan_results_digest") or "").strip()
    if not isinstance(coverage_snapshot, Mapping) or not isinstance(coverage_gate, Mapping):
        raise LedgerIntegrityError("ledger proposal coverage snapshot/gate is required")
    if not scan_results_digest:
        raise LedgerIntegrityError("ledger proposal scan results digest is required")
    expected_coverage_digest = coverage_digest_for_components(
        coverage=coverage_snapshot,
        coverage_gate=coverage_gate,
        publishable=proposal.get("coverage_passed") is True,
        scan_results_digest=scan_results_digest,
        current_growth_isolated=proposal.get("current_growth_isolated") is True,
    )
    if coverage_digest != expected_coverage_digest:
        raise LedgerIntegrityError("ledger proposal coverage digest mismatch")
    capability = str(proposal.get("causal_observer_capability") or "")
    if not capability:
        raise LedgerIntegrityError("ledger proposal causal capability is required")
    events = proposal.get("events")
    if not isinstance(events, list):
        raise LedgerIntegrityError("ledger proposal events must be a list")
    digest_events: list[dict[str, Any]] = []
    identities: set[tuple[str, str, str]] = set()
    for item in events:
        if not isinstance(item, Mapping) or not isinstance(item.get("raw"), Mapping):
            raise LedgerIntegrityError("ledger proposal event shape is invalid")
        raw_event = dict(item["raw"])
        validate_historical_observation(
            raw_event,
            trade_date=str(proposal.get("trade_date") or ""),
            market_data_date=str(raw_event.get("market_data_date") or ""),
            strict=True,
        )
        normalized = normalize_historical_event(
            raw_event,
            rules_fingerprint=str(proposal.get("rules_fingerprint") or ""),
            bootstrap=str(proposal.get("mode") or "") == LEDGER_MODE,
        )
        proposal_claim = item.get("claim")
        if not isinstance(proposal_claim, Mapping):
            raise LedgerIntegrityError("ledger proposal claim projection is required")
        if _canonical(dict(proposal_claim)) != _canonical(dict(normalized["claim"])):
            raise LedgerIntegrityError("ledger proposal claim projection mismatch")
        identity = event_identity(
            rules_fingerprint=str(proposal.get("rules_fingerprint") or ""),
            symbol=str(normalized["symbol"]),
            event_id=str(normalized["event_id"]),
        )
        if identity in identities:
            raise LedgerCollisionError(f"duplicate ledger proposal identity: {identity}")
        identities.add(identity)
        for field in (
            "symbol",
            "event_id",
            "event_revision",
            "historical_claim_revision",
            "analysis_lane",
            "claim_fingerprint",
        ):
            if str(item.get(field) or "") != str(normalized[field]):
                raise LedgerIntegrityError(f"ledger proposal {field} mismatch")
        digest_events.append(
            {
                **dict(item),
                "rules_fingerprint": str(
                    item.get("rules_fingerprint")
                    or proposal.get("rules_fingerprint")
                    or ""
                ),
            }
        )
    expected_digest = _proposal_digest(
        run_id=str(proposal.get("run_id") or ""),
        trade_date=str(proposal.get("trade_date") or ""),
        base_generation=str(proposal.get("base_generation") or ""),
        rules_fingerprint=str(proposal.get("rules_fingerprint") or ""),
        events=digest_events,
        coverage_digest=coverage_digest,
        coverage_passed=proposal.get("coverage_passed") is True,
        current_growth_isolated=proposal.get("current_growth_isolated") is True,
        causal_observer_capability=capability,
        event_count=int(proposal.get("event_count") or 0),
        digest_schema_version=digest_schema_version,
    )
    if int(proposal.get("event_count") or 0) != len(events):
        raise LedgerIntegrityError("ledger proposal event_count mismatch")
    # The builder records the digest of the full result set.  A proposal
    # cannot silently replace the coverage object while retaining its event
    # digest; the supervisor independently recomputes this against the
    # artifact result JSON.
    actual_digest = str(proposal.get("proposal_digest") or "")
    if not actual_digest or actual_digest != expected_digest:
        raise LedgerIntegrityError("ledger proposal digest mismatch")
    semantic_digest = str(proposal.get("semantic_digest") or "")
    if semantic_digest != actual_digest:
        raise LedgerIntegrityError("ledger proposal semantic_digest mismatch")
    return {"ok": True, "event_count": len(events), "proposal_digest": actual_digest, "coverage_digest": coverage_digest, "digest_schema_version": digest_schema_version}


def commit_succeeded_proposal(
    ledger: HistoricalLedger,
    *,
    run_id: str,
    delivery_state: str,
    coverage_passed: bool = True,
) -> dict[str, Any]:
    return ledger.commit(
        run_id=run_id,
        terminal_status="SUCCEEDED",
        delivery_state=delivery_state,
        coverage_passed=coverage_passed,
    )


def recover_succeeded_proposals(
    ledger: HistoricalLedger,
    run_ids: Iterable[str],
    *,
    delivery_state: str = "SENT",
) -> list[dict[str, Any]]:
    return ledger.recover_successful(run_ids, delivery_state=delivery_state)


__all__ = [
    "HistoricalLedger",
    "HistoricalLedgerStore",
    "HistoricalLedgerError",
    "HistoricalRuleMismatch",
    "LedgerBootstrapRequired",
    "LedgerGenerationMismatch",
    "LedgerCoverageError",
    "LedgerTerminalStateError",
    "LedgerCollisionError",
    "LedgerIntegrityError",
    "SCHEMA_VERSION",
    "PROPOSAL_DIGEST_SCHEMA_VERSION",
    "coverage_digest_for_scan",
    "coverage_digest_for_components",
    "HISTORICAL_LEDGER_SCHEMA_VERSION",
    "HISTORICAL_CLAIM_REVISION",
    "LEDGER_MODE",
    "DEFAULT_DELIVERY_KIND",
    "NO_SEND_PROVIDER_KEY_ID",
    "NO_SEND_PROVIDER_CHAT_HASH",
    "sign_late_delivery_proof",
    "historical_rules_fingerprint",
    "validate_historical_observation",
    "historical_claim_projection",
    "historical_claim_revision",
    "load_ledger_snapshot",
    "build_ledger_proposal",
    "validate_ledger_proposal",
    "commit_succeeded_proposal",
    "recover_succeeded_proposals",
    "event_identity",
    "normalize_historical_event",
    "build_historical_ledger_payload",
]
