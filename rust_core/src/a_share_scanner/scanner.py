from __future__ import annotations

import json
import tempfile
import traceback
import time
import math
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from chan_bsp.events import BSP_RULES_REVISION
from chan_recursive_engine.a_share.kline_cache import (
    KlineValidationError,
    combine_kline_batches,
    fetch_symbol_klines,
    load_cached_klines,
    load_or_fetch_symbol_klines,
    parse_datetime,
    resolve_scan_dates,
    trim_lookback_rows,
    write_cached_klines,
)
from chan_recursive_engine.a_share.universe import normalize_stock_meta
from chan_recursive_engine.io.data_sources import (
    TdxNoDataError,
    TdxProviderDataError,
    TdxTransportError,
)
from chan_recursive_engine.production_api import (
    build_official_sidepath_snapshot as build_l0_to_l4_delivery,
    prepare_official_same_level_bundle,
    validate_l0_to_l4_sidepath_bundle,
)
from mt5_sync_support.closed_bars import period_delta
from mt5_sync_support.higher_level import build_sidepath_signal_payloads
from mt5_sync_support.runtime import run_rust_l0


OFFICIAL_ENGINE = "sidepath_same_level"
_SHANGHAI = ZoneInfo("Asia/Shanghai")
SUPPORTED_LEVELS = ("L0", "L1", "L2", "L3", "L4")
SUPPORTED_BSP_CODES = ("1B", "2B", "3B", "1S", "2S", "3S")
FORMAL_CANDIDATE_STATES = {"TRIGGERED"}
FORMAL_ACTIONABILITY_STATES = {"ACTIVE", "LOCAL_AUDIT_ONLY"}
DEFAULT_COVERAGE = {
    "structure": "rust_l0_plus_official_same_level_l0_to_l4",
    "bsp": "official_chan_bsp_snapshot",
    "legacy_analysis_used": False,
    "historical_morphology_lane": True,
    "current_growth_interval_nesting_lane": True,
    "watch_requires_official_l0_movement": True,
    "supported_bsp_codes": list(SUPPORTED_BSP_CODES),
    "second_class_complete": False,
    "historical_second_class_morphology": True,
    "current_second_class_requires_realtime_first_anchor": True,
    "current_second_class_once_daily_available": False,
    "second_class_status": "historical_supported_current_requires_realtime_anchor",
    "second_class_limitation": (
        "Historical 2B/2S is retrospective target-level morphology and does "
        "not require interval nesting. Current-growth 2B/2S still requires a "
        "persisted realtime first-class anchor plus interval nesting."
    ),
    "full_market_performance_validated": False,
    # Current-growth 2B/2S remains explicitly unavailable on the daily
    # snapshot path until a causal prefix ledger is supplied.
    "causal_observer_capability": "disabled",
    "causal_observer_ready": False,
    "current_second_class_publishable": False,
    "causal_online_outbox_count": 0,
}

_HISTORICAL_LANES = {
    "historical_morphology",
    "historical",
    "retrospective_bootstrap",
}


_CAUSAL_SCHEMA_VERSION = "a_share_causal_observer_v1"
_ONLINE_OUTBOX_SOURCE = "online_outbox_only"


def _canonical_identity(value: Any) -> str:
    if isinstance(value, Mapping):
        try:
            return json.dumps(
                dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
        except (TypeError, ValueError):
            return ""
    return str(value or "").strip()


def _causal_observer_payload(event_bundle: Mapping[str, Any]) -> Mapping[str, Any] | None:
    if str(event_bundle.get("schema_version") or "") == _CAUSAL_SCHEMA_VERSION:
        return event_bundle
    for key in (
        "causal_observer",
        "causal_observation",
        "verified_causal_outbox",
        "causal",
    ):
        candidate = event_bundle.get(key)
        if (
            isinstance(candidate, Mapping)
            and str(candidate.get("schema_version") or "")
            == _CAUSAL_SCHEMA_VERSION
        ):
            return candidate
    return None


def _iter_current_second_class_candidates(
    value: Any,
    *,
    path: str = "<root>",
    inherited_lane: str = "",
) -> list[tuple[Mapping[str, Any], str]]:
    found: list[tuple[Mapping[str, Any], str]] = []
    if isinstance(value, Mapping):
        lane = str(
            value.get("analysis_lane")
            or value.get("lane")
            or value.get("source")
            or inherited_lane
            or ""
        ).strip().lower()
        code = str(value.get("bsp_code") or value.get("bsp_type") or "").strip().upper()
        if code in {"2B", "2S"} and lane not in _HISTORICAL_LANES:
            found.append((value, path))
            return found
        for key, nested in value.items():
            if key in {"coverage", "causal_gate"}:
                continue
            child_path = f"{path}.{key}" if path != "<root>" else str(key)
            found.extend(
                _iter_current_second_class_candidates(
                    nested, path=child_path, inherited_lane=lane
                )
            )
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for index, nested in enumerate(value):
            found.extend(
                _iter_current_second_class_candidates(
                    nested, path=f"{path}[{index}]", inherited_lane=inherited_lane
                )
            )
    return found


def _causal_identity(item: Mapping[str, Any]) -> tuple[str, str]:
    provenance = item.get("online_provenance")
    if provenance in (None, "", {}):
        provenance = item.get("causal_provenance")
    if provenance in (None, "", {}):
        provenance = item.get("confirmed_source") or item.get("causal_source")
    fingerprint = str(
        item.get("strategy_fingerprint")
        or item.get("causal_strategy_fingerprint")
        or (
            provenance.get("strategy_fingerprint")
            if isinstance(provenance, Mapping)
            else ""
        )
        or ""
    ).strip()
    return fingerprint, _canonical_identity(provenance)


def _validate_current_second_class_causal_outbox(
    event_bundle: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
) -> tuple[bool, str]:
    observer = _causal_observer_payload(event_bundle)
    if observer is None:
        return False, "causal observer schema must be a_share_causal_observer_v1"
    if str(observer.get("capability") or "").strip().lower() != "enabled":
        return False, "causal observer capability is not enabled"
    gate = observer.get("gate")
    if not isinstance(gate, Mapping) or gate.get("passed") is not True:
        return False, "causal observer gate did not pass"
    if gate.get("publishable") is not True:
        return False, "causal observer gate is not publishable"
    confirmed_source = str(
        gate.get("confirmed_source")
        or observer.get("confirmed_source")
        or ""
    ).strip().lower()
    if confirmed_source != _ONLINE_OUTBOX_SOURCE:
        return False, "causal observer provenance is not online_outbox_only"
    outbox = observer.get("outbox")
    if not isinstance(outbox, list) or not outbox:
        return False, "causal observer outbox is missing or empty"
    normalized_outbox: list[Mapping[str, Any]] = []
    for index, item in enumerate(outbox):
        if not isinstance(item, Mapping):
            return False, f"causal observer outbox entry {index} is malformed"
        event_id = str(item.get("event_id") or "").strip()
        event_revision = str(item.get("event_revision") or "").strip()
        fingerprint, provenance = _causal_identity(item)
        if not event_id or not event_revision or not fingerprint or not provenance:
            return False, f"causal observer outbox entry {index} identity is incomplete"
        normalized_outbox.append(item)
    for candidate in candidates:
        event_id = str(candidate.get("event_id") or "").strip()
        event_revision = str(candidate.get("event_revision") or "").strip()
        candidate_fp, candidate_provenance = _causal_identity(candidate)
        if not event_id or not event_revision or not candidate_fp or not candidate_provenance:
            return False, "current second-class candidate causal identity is incomplete"
        matches = [
            item
            for item in normalized_outbox
            if str(item.get("event_id") or "").strip() == event_id
            and str(item.get("event_revision") or "").strip() == event_revision
        ]
        if len(matches) != 1:
            return False, "current second-class candidate is absent from causal outbox"
        outbox_fp, outbox_provenance = _causal_identity(matches[0])
        if candidate_fp != outbox_fp or candidate_provenance != outbox_provenance:
            return False, "current second-class candidate causal identity mismatches outbox"
    return True, "verified online causal outbox"


def validate_current_second_class_causal_outbox(
    event_bundle: Mapping[str, Any],
) -> None:
    """Validate current 2B/2S against a real, identity-bound causal outbox."""
    candidates = [
        item
        for item, _ in _iter_current_second_class_candidates(event_bundle)
    ]
    if not candidates:
        return
    valid, reason = _validate_current_second_class_causal_outbox(
        event_bundle, candidates
    )
    if not valid:
        code = str(candidates[0].get("bsp_code") or candidates[0].get("bsp_type") or "2B").upper()
        raise OfficialAnalysisError(
            f"current_{code}_requires_verified_online_causal_outbox:{reason}"
        )


def _current_second_class_causal_gate(event_bundle: Mapping[str, Any]) -> bool:
    """Compatibility predicate backed by full schema/outbox validation."""
    try:
        validate_current_second_class_causal_outbox(event_bundle)
    except OfficialAnalysisError:
        return False
    return bool(
        _iter_current_second_class_candidates(event_bundle)
    )


def _reject_unverified_current_second_class(event_bundle: Mapping[str, Any]) -> None:
    validate_current_second_class_causal_outbox(event_bundle)


_BSP_LABELS = {
    "1B": "一买",
    "2B": "二买",
    "3B": "三买",
    "1S": "一卖",
    "2S": "二卖",
    "3S": "三卖",
}
_BUCKET_LABELS = {
    "confirmed": "结构确认",
    "watch": "尾部观察",
}


class OfficialAnalysisError(RuntimeError):
    """The current official analysis path could not produce a valid result."""


class TransientFetchError(RuntimeError):
    """A network/TDX/temporary-I/O failure eligible for bounded retry."""


def _exception_failure_code(exc: BaseException) -> tuple[str, str]:
    """Return a typed failure class without inferring transport from text.

    A parser ``KeyError`` or an unknown provider exception must never become a
    retryable fetch just because its message happens to contain ``tdx`` or
    ``network``.  Only explicit transient exceptions are retryable; known
    no-data/range outcomes are deterministic.
    """
    from .run_revision import RunRevisionMismatch
    if isinstance(exc, RunRevisionMismatch):
        return "run_revision_mismatch", "deterministic"
    if isinstance(exc, KlineValidationError):
        return "invalid_kline", "deterministic"
    if isinstance(exc, TdxProviderDataError):
        return "invalid_kline", "deterministic"
    if isinstance(exc, TdxNoDataError):
        return "tdx_no_data", "deterministic"
    if isinstance(exc, TdxTransportError):
        return "tdx_transport", "transient"
    if isinstance(exc, OfficialAnalysisError):
        return "official_analysis_error", "deterministic"
    if isinstance(exc, TransientFetchError):
        return "transient_fetch", "transient"
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "transient_io", "transient"
    message = str(exc or "").strip().lower()
    # These are complete, provider-defined no-data/range outcomes.  Do not
    # reduce this to a broad ``tdx``/``empty`` substring test.
    if any(
        message.startswith(prefix)
        for prefix in (
            "no_kline_rows_fetched",
            "tdx_no_rows_in_requested_range",
            "tdx_empty_response",
            "tdx_empty_first_page",
            "yfinance returned no bars",
            "yfinance bars are empty after normalization",
        )
    ):
        return "no_data", "deterministic"
    return "unknown", "unknown"


OFFICIAL_FAILURE_DIAGNOSTICS_SCHEMA = "a_share_official_failure_diagnostics_v1"


def build_official_failure_diagnostics(
    symbol: str,
    exc: BaseException,
    *,
    stage: str = "official_analysis",
    severe: bool | None = None,
) -> dict[str, Any]:
    """Return structured fail-closed diagnostics without changing BSP rules."""

    failure_code, failure_class = _exception_failure_code(exc)
    message = str(exc or "").strip()
    is_severe = bool(severe) if severe is not None else (
        isinstance(exc, OfficialAnalysisError)
        and any(marker in message.lower() for marker in ("severe", "contract_failed", "middle", "source_internal_gap"))
    )
    return {
        "schema_version": OFFICIAL_FAILURE_DIAGNOSTICS_SCHEMA,
        "symbol": str(symbol),
        "stage": str(stage),
        "failure_code": failure_code,
        "failure_class": failure_class,
        "exception_type": type(exc).__name__,
        "reason": message,
        "severe": is_severe,
        "fail_closed": True,
        "candidate_count": 0,
        "same_level_rules": "unchanged",
        "final_walk_rules": "unchanged",
        "quality_gate": "unchanged",
        "failure_context": dict(getattr(exc, "failure_context", {}) or {}),
    }


official_failure_diagnostics = build_official_failure_diagnostics


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _event_datetime(event: Mapping[str, Any]) -> datetime | None:
    trigger = event.get("trigger")
    trigger_map = dict(trigger) if isinstance(trigger, Mapping) else {}
    for value in (
        trigger_map.get("triggered_at"),
        event.get("event_time"),
        event.get("detected_at"),
        event.get("observed_at"),
        event.get("structure_time"),
    ):
        parsed = parse_datetime(value)
        if parsed is not None:
            return parsed
    return None


def _level_counts(bundle: Mapping[str, Any]) -> dict[str, int]:
    levels = bundle.get("levels")
    level_map = dict(levels) if isinstance(levels, Mapping) else {}
    result: dict[str, int] = {}
    for level in SUPPORTED_LEVELS:
        payload = level_map.get(level)
        item = dict(payload) if isinstance(payload, Mapping) else {}
        segments = item.get("segments")
        result[level] = (
            len(segments)
            if isinstance(segments, list)
            else _as_int(item.get("segment_count"))
        )
    return result


def _compact_contract(validation: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "passed": validation.get("passed") is True,
        "bundle_revision": str(validation.get("bundle_revision") or ""),
        "error_count": len(validation.get("errors") or []),
        "warning_count": len(validation.get("warnings") or []),
        "errors": [str(item) for item in (validation.get("errors") or [])[:20]],
        "warnings": [str(item) for item in (validation.get("warnings") or [])[:20]],
    }


def _select_closed_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    now: datetime | None = None,
    bar_time_semantics: str = "end",
) -> list[dict[str, Any]]:
    """Use explicit A-share bar timestamp semantics to select closed bars."""
    cutoff_value = now or datetime.now(tz=_SHANGHAI)
    if cutoff_value.tzinfo is not None:
        cutoff = cutoff_value.astimezone(_SHANGHAI).replace(tzinfo=None)
    else:
        # Naive test/config clocks are interpreted as Asia/Shanghai rather
        # than the host's local timezone.
        cutoff = cutoff_value
    delta = period_delta(base_level)
    semantics = str(bar_time_semantics or "").strip().lower()
    if semantics not in {"end", "open"}:
        raise OfficialAnalysisError(
            f"unsupported_bar_time_semantics: {bar_time_semantics}"
        )
    selected: list[dict[str, Any]] = []
    previous: datetime | None = None
    for raw in rows:
        row = dict(raw)
        opened = parse_datetime(
            row.get("time") or row.get("datetime") or row.get("timestamp")
        )
        if opened is None:
            raise OfficialAnalysisError("invalid_kline_time")
        if previous is not None and opened <= previous:
            raise OfficialAnalysisError("kline_time_not_strictly_increasing")
        previous = opened
        closed_at = opened if semantics == "end" else opened + delta
        if closed_at <= cutoff:
            row["closed_at"] = closed_at.strftime("%Y-%m-%d %H:%M:%S")
            selected.append(row)
    return selected


def analyze_official_snapshot(
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]],
    rust_bin: str | Path,
    rust_timeout_seconds: int = 300,
    bsp_expire_minutes: int = 1_440,
    require_prospective: bool = True,
    include_structure_bundle: bool = False,
    include_l0_signals: bool = False,
    l0_screening_policy: Mapping[str, Any] | None = None,
    l0_end_previous: Mapping[str, Any] | None = None,
    l0_end_observed_at: str | None = None,
    l0_end_replay: bool = False,
    first_class_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    ledger: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the current Rust L0, official same-level, and official BSP chain."""
    rows = [dict(row) for row in klines if isinstance(row, Mapping)]
    if not rows:
        raise OfficialAnalysisError("no_closed_klines")
    # The library boundary must not accept configuration-shaped anchor
    # ledgers.  Current 2B/2S may only be authorized by the internal causal
    # observer object and its identity-bound online outbox, never by a caller
    # supplied list that can be injected from daily config.
    if (
        first_class_anchor_ledger is not None
        or anchor_ledger is not None
        or ledger is not None
    ):
        raise OfficialAnalysisError(
            "anchor_ledger_injection_forbidden_at_official_analysis_boundary"
        )

    safe_symbol = (
        "".join(ch if ch.isalnum() else "_" for ch in str(symbol)).strip("_")
        or "symbol"
    )
    with tempfile.TemporaryDirectory(prefix=f"chan_a_share_{safe_symbol}_") as temp:
        csv_path = Path(temp) / f"{safe_symbol}_{str(base_level).upper()}.csv"
        rust_payload = run_rust_l0(
            rows,
            csv_path,
            str(rust_bin),
            str(base_level).upper(),
            max(1, int(rust_timeout_seconds)),
        )

    l0_segments = rust_payload.get("segments")
    if not isinstance(l0_segments, list) or not l0_segments:
        raise OfficialAnalysisError("rust_l0_returned_no_segments")

    try:
        raw_bundle = build_l0_to_l4_delivery(
            l0_segments,
            symbol=str(symbol),
            base_level=str(base_level).upper(),
        )
    except RuntimeError as exc:
        if not str(exc).startswith("single_chain_formal_source_internal_gap:"):
            raise
        failure = OfficialAnalysisError(str(exc))
        failure.failure_context = {"source_internal_gap": True,
            "unconfirmed_source_segments": [{key: row.get(key) for key in ("idx", "t1", "t2", "p1", "p2", "is_sure")}
                for row in l0_segments if row.get("is_sure") is False]}
        raise failure from exc
    bundle = prepare_official_same_level_bundle(raw_bundle)
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    compact_validation = _compact_contract(validation)
    if not compact_validation["passed"]:
        errors = "; ".join(compact_validation["errors"][:5])
        failure = OfficialAnalysisError(
            f"official_sidepath_contract_failed: {errors or 'unknown error'}"
        )
        failure.failure_context = {"contract_validation": dict(validation),
            "tail_windows": {row.get("level"): dict((row.get("payload") or {}).get("whole_priority_diagnostics") or {}).get("tail_window_optimization")
                for row in (bundle.get("analysis_report") or {}).get("levels") or []}}
        raise failure

    signal_bundle = build_sidepath_signal_payloads(
        bundle,
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        klines=rows,
        # No caller/config ledger is passed across this boundary.  An
        # explicit causal observer integration, when enabled, must provide
        # its verified outbox object through the event bundle itself.
        first_class_anchor_ledger=[],
        # Stock uses end-labelled 5M bars and its own lifetime/state adapter
        # below.  Do not also invoke the MT5 open-labelled market adapter.
        _include_mt5_fractal_signals=False,
        expire_minutes=max(1, int(bsp_expire_minutes)),
    )
    event_bundle = signal_bundle.get("bsp_events")
    if not isinstance(event_bundle, Mapping) and not include_l0_signals:
        raise OfficialAnalysisError("official_bsp_bundle_missing")
    event_payload = dict(event_bundle or {})
    if str(event_payload.get("status") or "") != "ok" and not include_l0_signals:
        reason = str(event_payload.get("reason") or "unknown error")
        raise OfficialAnalysisError(f"official_bsp_unavailable: {reason}")
    # Carry the causal publication gate into the bottom-level candidate
    # adapter.  The default production snapshot is disabled, so a current
    # 2B/2S cannot be smuggled through by calling the adapter directly.
    event_payload.setdefault("coverage", dict(DEFAULT_COVERAGE))
    prospective_diagnostics = event_payload.get(
        "prospective_tail_diagnostics"
    )
    prospective_map = (
        dict(prospective_diagnostics)
        if isinstance(prospective_diagnostics, Mapping)
        else {}
    )
    if require_prospective and not include_l0_signals and str(
        prospective_map.get("status") or ""
    ) != "ok":
        reason = str(
            prospective_map.get("reason")
            or "prospective_tail_diagnostics_missing"
        )
        raise OfficialAnalysisError(
            f"official_prospective_tail_unavailable: {reason}"
        )

    result = {
        "official_engine": OFFICIAL_ENGINE,
        "bsp_rules_revision": BSP_RULES_REVISION,
        "level_counts": _level_counts(bundle),
        "contract_validation": compact_validation,
        "event_bundle": event_payload,
        "signal_status": str(signal_bundle.get("signal_status") or "ok"),
        "signal_failures": dict(signal_bundle.get("signal_failures") or {}),
        "prospective_tail_diagnostics": prospective_map,
        "coverage": dict(DEFAULT_COVERAGE),
    }
    if include_l0_signals:
        from .l0_signals import build_l0_signal_bundle
        from .l0_watch import build_l0_watch_bundle
        observed_at = l0_end_observed_at or datetime.now(_SHANGHAI).isoformat(timespec="microseconds")
        result["l0_signal_bundle"] = build_l0_signal_bundle(
            bundle=bundle, klines=rows, symbol=symbol, base_level=base_level,
            expire_minutes=max(1, int(bsp_expire_minutes)), screening_policy=l0_screening_policy,
            rust_payload=rust_payload,
            previous_signal_state=(l0_end_previous or {}).get("confirmed_signal_state") or {},
            observed_at=observed_at, replay=l0_end_replay, rust_bin=rust_bin)
        result["l0_watch_bundle"] = build_l0_watch_bundle(
            bundle=bundle, klines=rows, symbol=symbol, base_level=base_level)
        from .l0_end_observer import reconcile_l0_end_observer, observer_revision
        from .historical_ledger import historical_rules_fingerprint
        state, observations = reconcile_l0_end_observer(
            l0_end_previous or {}, bundle=bundle, rust_payload=rust_payload,
            rows=rows, symbol=symbol, base_level=base_level,
            strategy_revision=historical_rules_fingerprint() + ":" + observer_revision(),
            observed_at=observed_at,
            replay=l0_end_replay, outer_watch_bundle=result["l0_watch_bundle"])
        # The existing immutable report/state generation commits both the
        # revocable observer and the causal confirmed-signal ledger together.
        state["confirmed_signal_state"] = result["l0_signal_bundle"].pop("signal_state_proposal")
        result["l0_watch_bundle"]["end_observations"] = observations
        observations["divergence_predictions"] = [
            {**event, "snapshot_evaluated_at": observed_at}
            for event in result["l0_watch_bundle"].get("events") or []
            if event.get("observation_category") == "STRUCTURE_DIVERGENCE_PREDICTION"]
        result["l0_end_state_proposal"] = state
    # The stock scanner's historical contract intentionally remains unchanged
    # by default.  Index/report consumers can opt in to the already validated
    # official structure payload without running a second or legacy analysis
    # lane.  Keep this projection additive so callers cannot mutate the
    # producer bundle through a shared reference.
    if include_structure_bundle:
        result["structure_bundle"] = {
            "schema_version": "a_share_official_structure_bundle_v1",
            "official_engine": OFFICIAL_ENGINE,
            "symbol": str(symbol),
            "base_level": str(base_level).upper(),
            "generated_at": str(bundle.get("generated_at") or ""),
            "levels": bundle.get("levels") or {},
            "centers_by_level": bundle.get("centers_by_level") or {},
            "centers": bundle.get("centers_by_level") or {},
            "manifest": bundle.get("manifest") or {},
            "analysis": bundle.get("analysis_report") or {},
            "analysis_report": bundle.get("analysis_report") or {},
            "contract": compact_validation,
            "contract_validation": compact_validation,
            "bsp": event_payload,
            "bsp_events": event_payload,
            "signal_status": str(signal_bundle.get("signal_status") or "ok"),
            "signal_failures": dict(signal_bundle.get("signal_failures") or {}),
            "prospective_tail_diagnostics": prospective_map,
            "mt5_combined_display": bundle.get("mt5_combined_display") or {},
            "provenance": bundle.get("provenance") or [],
            "anomalies": bundle.get("anomalies") or [],
        }
    return result


def _candidate_from_event(
    event: Mapping[str, Any],
    *,
    symbol: str,
    name: str,
    candidate_bucket: str,
) -> dict[str, Any]:
    bsp_code = str(event.get("bsp_code") or "").upper()
    side = str(event.get("side") or "").lower()
    readiness = event.get("readiness")
    trigger = event.get("trigger")
    invalidation = event.get("invalidation")
    revisions = event.get("revisions")
    event_dt = _event_datetime(event)
    return {
        "rank": 0,
        "symbol": str(symbol),
        "name": str(name),
        "side": side,
        "side_label": "买" if side == "buy" else "卖",
        "bsp_code": bsp_code,
        "bsp_label": _BSP_LABELS.get(bsp_code, bsp_code),
        "bsp_family": str(event.get("bsp_family") or ""),
        "target_level": str(event.get("target_level") or ""),
        "candidate_bucket": candidate_bucket,
        "candidate_bucket_label": _BUCKET_LABELS[candidate_bucket],
        "analysis_lane": str(event.get("analysis_lane") or ""),
        "analysis_state": str(event.get("analysis_state") or ""),
        "readiness_status": str(
            dict(readiness).get("status") if isinstance(readiness, Mapping) else ""
        ),
        "trigger_status": str(
            dict(trigger).get("status") if isinstance(trigger, Mapping) else ""
        ),
        "actionability_status": str(
            dict(event.get("actionability") or {}).get("status")
            if isinstance(event.get("actionability"), Mapping)
            else ""
        ),
        "event_time": event_dt.strftime("%Y-%m-%d %H:%M:%S") if event_dt else "",
        "event_price": round(_as_float(event.get("event_price")), 8),
        "formal_bsp": bool(event.get("formal_bsp", True))
        if candidate_bucket == "confirmed"
        else False,
        "is_prospective": candidate_bucket == "watch",
        "event_id": str(event.get("event_id") or ""),
        "event_revision": str(event.get("event_revision") or ""),
        "first_observed_trade_date": str(
            event.get("first_observed_trade_date")
            or event.get("market_data_date")
            or ""
        ),
        "first_observed_at": str(event.get("first_observed_at") or ""),
        "observation_mode": str(event.get("observation_mode") or "production"),
        "historical_claim_revision": str(
            event.get("historical_claim_revision") or ""
        ),
        "historical_rules_fingerprint": str(
            event.get("historical_rules_fingerprint")
            or event.get("rules_fingerprint")
            or ""
        ),
        "official_engine": OFFICIAL_ENGINE,
        "bsp_rules_revision": str(
            dict(revisions).get("bsp_rules_revision")
            if isinstance(revisions, Mapping)
            else BSP_RULES_REVISION
        )
        or BSP_RULES_REVISION,
        "readiness": dict(readiness) if isinstance(readiness, Mapping) else {},
        "watch_stage_eligibility": (
            dict(event.get("watch_stage_eligibility") or {})
            if isinstance(event.get("watch_stage_eligibility"), Mapping)
            else {}
        ),
        "trigger": dict(trigger) if isinstance(trigger, Mapping) else {},
        "invalidation": (
            dict(invalidation) if isinstance(invalidation, Mapping) else {}
        ),
        "event_reference": {
            "schema_version": str(event.get("schema_version") or ""),
            "event_id": str(event.get("event_id") or ""),
            "event_revision": str(event.get("event_revision") or ""),
            "as_of_root_l0_idx": event.get("as_of_root_l0_idx"),
        },
    }


def l0_recommendation_candidates(payload: Mapping[str, Any], *, symbol: str, name: str) -> list[dict[str, Any]]:
    """Project only proven formal terminal-fractal signals into recommendations."""
    from .fractal_bsp import fractal_signal_verified
    candidates = []
    for event in payload.get("recommendations") or []:
        fractal = event.get("signal_kind") == "divergence_fractal"
        if not fractal or not fractal_signal_verified(event):
            continue
        row = _candidate_from_event(event, symbol=symbol, name=name, candidate_bucket="confirmed")
        row.update(candidate_bucket_label="分型触发买卖点" if fractal else "L0结构确认", confirmation_time=event.get("confirmation_time", ""),
                   evidence_confirmation_time=event.get("evidence_confirmation_time"),
                   completion_evidence_time=event.get("completion_evidence_time"),
                   confirmation_time_basis=event.get("confirmation_time_basis"),
                   first_discovered_at=event.get("first_discovered_at"),
                   first_observed_at=event.get("first_observed_at"),
                   first_observed_market_time=event.get("first_observed_market_time"),
                   first_observed_trade_date=str(event.get("first_observed_market_time") or "")[:10],
                   discovery_time_basis=event.get("discovery_time_basis"),
                   recommendation_basis=event.get("recommendation_basis", ""),
                   execution_claimed=False, freshness=dict(event.get("freshness") or {}),
                   evidence=dict(event.get("evidence") or {}),
                   stock_screening=dict(event.get("stock_screening") or {}),
                   internal_divergence=dict(event.get("internal_divergence") or {}),
                   current_price=event.get("current_price"), entry_gap_pct=event.get("entry_gap_pct"),
                   signal_kind=event.get("signal_kind"), signal_confirmed=event.get("signal_confirmed"),
                   formal_completion=event.get("formal_completion"),
                   movement_complete_required=event.get("movement_complete_required"),
                   signal_time=event.get("signal_time"), signal_price=event.get("signal_price"),
                   fractal_confirmation_time=event.get("fractal_confirmation_time"),
                   first_trigger_fractal_evidence=dict(event.get("first_trigger_fractal_evidence") or {}),
                   signal_evidence=dict(event.get("signal_evidence") or {}))
        candidates.append(row)
    # Nearer prices rank first within the same stock screening result.  A
    # configured distance limit is enforced by the signal adapter itself.
    candidates.sort(key=lambda row: (abs(float(row.get("entry_gap_pct") or 0)),
                                     float((row.get("freshness") or {}).get("event_age_bars") or 0)))
    return candidates


def extract_daily_candidates(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    name: str,
    market_data_date: str,
) -> list[dict[str, Any]]:
    """Map only current official BSP evidence into daily report candidates."""
    _reject_unverified_current_second_class(event_bundle)
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    sources: tuple[tuple[str, Sequence[Any]], ...] = (
        ("confirmed", list(event_bundle.get("events") or [])),
        ("watch", list(event_bundle.get("prospective_tail_setups") or [])),
    )
    for bucket, events in sources:
        for raw in events:
            if not isinstance(raw, Mapping):
                continue
            event = dict(raw)
            bsp_code = str(event.get("bsp_code") or "").upper()
            side = str(event.get("side") or "").lower()
            state = str(event.get("analysis_state") or "").upper()
            target_level = str(event.get("target_level") or "").upper()
            event_dt = _event_datetime(event)
            if (
                bsp_code not in SUPPORTED_BSP_CODES
                or side not in {"buy", "sell"}
                or target_level != "L1"
                or event_dt is None
                or event_dt.strftime("%Y-%m-%d") != str(market_data_date)
            ):
                continue
            if bucket == "confirmed" and state not in FORMAL_CANDIDATE_STATES:
                continue
            if bucket == "confirmed":
                trigger = event.get("trigger")
                freshness = event.get("freshness")
                trigger_map = (
                    dict(trigger) if isinstance(trigger, Mapping) else {}
                )
                freshness_map = (
                    dict(freshness)
                    if isinstance(freshness, Mapping)
                    else {}
                )
                if (
                    str(trigger_map.get("status") or "") != "TRIGGERED"
                    or freshness_map.get("fresh") is not True
                    or str(
                        dict(event.get("actionability") or {}).get(
                            "status"
                        )
                    )
                    not in FORMAL_ACTIONABILITY_STATES
                ):
                    continue
            if bucket == "watch":
                watch_stage = event.get("watch_stage_eligibility")
                watch_stage_map = (
                    dict(watch_stage)
                    if isinstance(watch_stage, Mapping)
                    else {}
                )
                if (
                    event.get("is_prospective") is not True
                    or str(watch_stage_map.get("status") or "") != "READY"
                ):
                    continue
            key = (
                str(event.get("event_id") or ""),
                str(event.get("event_revision") or ""),
            )
            if not key[0] or key in seen:
                continue
            seen.add(key)
            candidates.append(
                _candidate_from_event(
                    event,
                    symbol=symbol,
                    name=name,
                    candidate_bucket=bucket,
                )
            )

    bucket_order = {"confirmed": 0, "watch": 1}
    side_order = {"buy": 0, "sell": 1}
    candidates.sort(
        key=lambda item: (
            bucket_order.get(str(item.get("candidate_bucket")), 9),
            -int(
                _event_datetime(item).timestamp()
                if _event_datetime(item) is not None
                else 0
            ),
            side_order.get(str(item.get("side")), 9),
            str(item.get("symbol") or ""),
            str(item.get("event_id") or ""),
        )
    )
    return candidates


def _load_rows(
    *,
    symbol: str,
    config: Mapping[str, Any],
    start_dt: datetime,
    end_dt_exclusive: datetime,
    fetcher: Callable[..., list[dict[str, Any]]] | None,
) -> list[dict[str, Any]]:
    cache_root = Path(
        str(config.get("cache_root") or "data/a_share/kline_cache")
    )
    base_level = str(config.get("base_level") or "5M").upper()
    bar_time_semantics = str(config.get("bar_time_semantics") or "end").lower()
    market = str(config.get("market") or "cn_sh_sz")
    refresh = bool(config.get("refresh", True))
    fallback_source = str(config.get("fallback_data_source") or "")
    fallback_timeout = max(5, min(60, _as_int(config.get("fallback_timeout_seconds"), 45)))
    # Source isolation remains mandatory even after the fallback is disabled.
    bind_source = fetcher is None
    cache_invalid = False
    try:
        cached_source = load_cached_klines(
            cache_root,
            symbol,
            base_level,
            bar_time_semantics=bar_time_semantics,
            market=market,
        )
    except KlineValidationError:
        # Offline scans must not touch the network.  A refresh is allowed to
        # repair the file, but the invalid rows are never a merge source.
        if not refresh:
            raise
        cache_invalid = True
        cached_source = []
    if not refresh:
        cached = trim_lookback_rows(
            cached_source,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
        )
        if not cached:
            raise OfficialAnalysisError("offline_cache_miss")
        return cached
    cached = trim_lookback_rows(
        cached_source,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
    )
    if cache_invalid:
        # Delegate to the cache layer's full-range, strict, atomic repair
        # path.  It preserves the original invalid file on every failure.
        return load_or_fetch_symbol_klines(
            symbol=symbol,
            cache_root=cache_root,
            base_level=base_level,
            bar_time_semantics=bar_time_semantics,
            market=market,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            data_source=str(config.get("data_source") or "tdx"),
            max_retry=max(1, _as_int(config.get("max_retry"), 3)),
            max_bars=max(1, _as_int(config.get("max_bars"), 20_000)),
            refresh=True,
            fetcher=fetcher,
            min_rows_for_cache=max(0, _as_int(config.get("min_kline_count"), 800)),
            fallback_data_source=fallback_source,
            fallback_timeout_seconds=fallback_timeout,
        )
    if cached:
        latest_dt = parse_datetime(cached[-1].get("time"))
        if latest_dt is None:
            raise OfficialAnalysisError("invalid_cached_kline_time")
        overlap_days = max(
            1, _as_int(config.get("refresh_overlap_days"), 5)
        )
        fetch_start = max(
            start_dt,
            latest_dt - timedelta(days=overlap_days),
        )
        provenance = dict(getattr(cached_source, "provenance", {}) or {})
        source_replacement_required = bind_source and not (provenance.get("provider") == "tdx"
                and provenance.get("price_adjustment") == "unadjusted"
                and provenance.get("volume_unit") == "shares"
                and provenance.get("bar_time_semantics") == bar_time_semantics)
        if source_replacement_required:
            # Legacy/unbound or alternate-source caches require a complete
            # source replacement before the next authoritative snapshot.
            fetch_start = start_dt
        try:
            fetched = fetch_symbol_klines(
                symbol=symbol,
                base_level=base_level,
                start_dt=fetch_start,
                end_dt_exclusive=end_dt_exclusive,
                data_source=str(config.get("data_source") or "tdx"),
                max_retry=max(1, _as_int(config.get("max_retry"), 3)),
                max_bars=max(1, _as_int(config.get("max_bars"), 20_000)),
                bar_time_semantics=bar_time_semantics,
                market=market,
                fetcher=fetcher,
                fallback_data_source=fallback_source,
                fallback_start_dt=start_dt,
                fallback_timeout_seconds=fallback_timeout,
                fallback_min_rows=max(800, _as_int(config.get("min_kline_count"), 800)),
            )
        except KlineValidationError:
            # A malformed provider response is deterministic and must be
            # surfaced to scan_symbol as invalid_kline, never hidden behind
            # an older valid cache.
            raise
        except TdxTransportError:
            # A typed TDX boundary failure must reach the scanner retry
            # classifier; do not silently fall back to stale cached bars.
            raise
        except (TimeoutError, ConnectionError) as exc:
            if source_replacement_required or bool(config.get("strict_transient_fetch")) or bool(config.get("strict_production_gate")):
                raise TransientFetchError(f"transient_fetch:{type(exc).__name__}") from exc
            return cached
        except Exception:
            # Deterministic/no-data and parser/unknown errors are not
            # transport failures.  In strict mode preserve their type so the
            # caller records deterministic or unknown instead of retrying.
            if source_replacement_required or bool(config.get("strict_transient_fetch")) or bool(config.get("strict_production_gate")):
                raise
            return cached
        if not fetched:
            if source_replacement_required or bool(config.get("strict_transient_fetch")) or bool(config.get("strict_production_gate")):
                raise OfficialAnalysisError("no_kline_rows_fetched")
            return cached
        merged = combine_kline_batches(cached, fetched, start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive, require_source_binding=bind_source)
        write_cached_klines(
            cache_root,
            symbol,
            merged,
            base_level=base_level,
            bar_time_semantics=bar_time_semantics,
            market=market,
        )
        return merged
    return load_or_fetch_symbol_klines(
        symbol=symbol,
        cache_root=cache_root,
        base_level=base_level,
        bar_time_semantics=bar_time_semantics,
        market=market,
        start_dt=start_dt,
        end_dt_exclusive=end_dt_exclusive,
        data_source=str(config.get("data_source") or "tdx"),
        max_retry=max(1, _as_int(config.get("max_retry"), 3)),
        max_bars=max(1, _as_int(config.get("max_bars"), 20_000)),
        refresh=True,
        fetcher=fetcher,
        min_rows_for_cache=max(
            0, _as_int(config.get("min_kline_count"), 800)
        ),
        fallback_data_source=fallback_source,
        fallback_timeout_seconds=fallback_timeout,
    )


def scan_symbol(
    *,
    stock: Any,
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    meta = normalize_stock_meta(stock)
    raw_symbol = (
        str(stock.get("symbol") or stock.get("code") or "")
        if isinstance(stock, Mapping)
        else str(getattr(stock, "symbol", "") or "")
    )
    raw_name = (
        str(stock.get("name") or "")
        if isinstance(stock, Mapping)
        else str(getattr(stock, "name", "") or "")
    )
    if meta is None:
        return {
            "symbol": raw_symbol,
            "name": raw_name,
            "ok": False,
            "reason": "symbol_filtered",
            "failure_code": "symbol_filtered",
            "failure_class": "deterministic",
            "candidates": [],
        }

    requested_trade_date = str(
        config.get("end_date") or datetime.now().strftime("%Y-%m-%d")
    )
    base_level = str(config.get("base_level") or "5M").upper()
    started_at = datetime.now()
    try:
        start_dt, end_dt_exclusive = resolve_scan_dates(
            end_date=requested_trade_date,
            lookback_days=max(1, _as_int(config.get("lookback_days"), 183)),
        )
        rows = _load_rows(
            symbol=meta.symbol,
            config=config,
            start_dt=start_dt,
            end_dt_exclusive=end_dt_exclusive,
            fetcher=fetcher,
        )
        closed_rows = _select_closed_rows(
            rows,
            base_level=base_level,
            now=config.get("_now")
            if isinstance(config.get("_now"), datetime)
            else None,
            bar_time_semantics=str(
                config.get("bar_time_semantics") or "end"
            ),
        )
        if not closed_rows:
            raise OfficialAnalysisError("no_closed_klines")
        market_data_time = str(closed_rows[-1].get("closed_at") or closed_rows[-1].get("time") or "")
        market_dt = parse_datetime(market_data_time)
        market_data_date = (
            market_dt.strftime("%Y-%m-%d") if market_dt is not None else ""
        )
        if (
            bool(config.get("require_trade_date_match", True))
            and market_data_date != requested_trade_date
        ):
            return {
                "symbol": meta.symbol,
                "name": meta.name,
                "ok": False,
                "reason": "requested_trade_date_not_available",
                "requested_trade_date": requested_trade_date,
                "market_data_date": market_data_date,
                "market_data_time": market_data_time,
                "kline_count": len(closed_rows),
                "failure_code": "requested_trade_date_not_available",
                "failure_class": "deterministic",
                "candidates": [],
            }
        if (
            bool(config.get("require_session_close", True))
            and base_level != "1D"
            and market_dt is not None
        ):
            close_text = str(
                config.get("session_close_min_time") or "15:00:00"
            )
            try:
                close_floor = datetime.strptime(
                    close_text,
                    "%H:%M:%S",
                ).time()
            except ValueError as exc:
                raise OfficialAnalysisError(
                    f"invalid_session_close_min_time: {close_text}"
                ) from exc
            if market_dt.time() < close_floor:
                return {
                    "symbol": meta.symbol,
                    "name": meta.name,
                    "ok": False,
                    "reason": "market_session_not_closed_in_data",
                    "requested_trade_date": requested_trade_date,
                    "market_data_date": market_data_date,
                    "market_data_time": market_data_time,
                    "kline_count": len(closed_rows),
                    "failure_code": "market_session_not_closed_in_data",
                    "failure_class": "deterministic",
                    "candidates": [],
                }

        minimum = max(1, _as_int(config.get("min_kline_count"), 800))
        if len(closed_rows) < minimum:
            raise OfficialAnalysisError(
                f"kline_count_below_{minimum}: {len(closed_rows)}"
            )
        end_previous = {}
        if config.get("l0_end_state_generation"):
            state_path = Path(str(config["l0_end_state_generation"])) / (meta.symbol.replace(".", "_") + ".json")
            if state_path.is_file():
                end_previous = json.loads(state_path.read_text(encoding="utf-8"))
        analysis = analyze_official_snapshot(
            symbol=meta.symbol,
            base_level=base_level,
            klines=closed_rows,
            rust_bin=str(config.get("rust_bin") or ""),
            rust_timeout_seconds=max(
                1, _as_int(config.get("rust_timeout_seconds"), 300)
            ),
            bsp_expire_minutes=max(
                1, _as_int(config.get("bsp_expire_minutes"), 1_440)
            ),
            require_prospective=_as_int(config.get("watch_n"), 80) > 0,
            include_l0_signals=str(config.get("recommendation_level", "L0")).upper() == "L0",
            l0_screening_policy=config.get("l0_screening_policy"),
            l0_end_previous=end_previous,
            first_class_anchor_ledger=(
                config.get("first_class_anchor_ledger")
                if isinstance(config.get("first_class_anchor_ledger"), Sequence)
                and not isinstance(config.get("first_class_anchor_ledger"), (str, bytes))
                else None
            ),
        )
        worker_revision = {}
        expectation = config.get("run_revision_expectation")
        if isinstance(expectation, Mapping):
            from .run_revision import validate_worker_analysis_revision
            worker_revision = validate_worker_analysis_revision(
                analysis, expectation, symbol=meta.symbol)
        if str(config.get("recommendation_level", "L0")).upper() == "L0":
            candidates = l0_recommendation_candidates(
                analysis.get("l0_signal_bundle") or {}, symbol=meta.symbol, name=meta.name)
        else:
            candidates = extract_daily_candidates(
                event_bundle=analysis["event_bundle"], symbol=meta.symbol,
                name=meta.name, market_data_date=market_data_date)
        event_bundle = analysis["event_bundle"]
        snapshot_evaluated_at = datetime.now(_SHANGHAI).isoformat(timespec="seconds")
        for candidate in candidates:
            candidate["snapshot_evaluated_at"] = snapshot_evaluated_at
        return {
            "symbol": meta.symbol,
            "name": meta.name,
            "ok": True,
            "reason": "ok",
            "requested_trade_date": requested_trade_date,
            "market_data_date": market_data_date,
            "market_data_time": market_data_time,
            "kline_count": len(closed_rows),
            "latest_close": round(
                _as_float(closed_rows[-1].get("close")), 8
            ),
            "snapshot_evaluated_at": snapshot_evaluated_at,
            "data_provenance": dict(getattr(rows, "provenance", {}) or {}),
            "official_engine": analysis["official_engine"],
            "bsp_rules_revision": analysis["bsp_rules_revision"],
            "level_counts": dict(analysis["level_counts"]),
            "contract_validation": dict(analysis["contract_validation"]),
            "worker_revision": worker_revision,
            "official_event_count": _as_int(event_bundle.get("event_count")),
            "historical_morphology_event_count": _as_int(
                event_bundle.get("historical_morphology_event_count")
            ),
            "historical_morphology_counts_by_family": dict(
                event_bundle.get("historical_morphology_counts_by_family") or {}
            ),
            "second_class_diagnostics": dict(
                event_bundle.get("second_class_diagnostics") or {}
            ),
            "triggered_event_count": _as_int(
                event_bundle.get("triggered_count")
            ),
            "prospective_tail_setup_count": _as_int(
                event_bundle.get("prospective_tail_setup_count")
            ),
            "prewatch_tail_setup_count": _as_int(
                event_bundle.get("prewatch_tail_setup_count")
            ),
            "prospective_tail_diagnostics": dict(
                analysis["prospective_tail_diagnostics"]
            ),
            "historical_morphology_events": [
                dict(event)
                for event in (
                    event_bundle.get("historical_morphology_events") or []
                )
                if isinstance(event, Mapping)
            ],
            "current_growth_events": [
                dict(event)
                for event in (event_bundle.get("events") or [])
                if isinstance(event, Mapping)
            ],
            "prewatch_tail_setups": [
                dict(event)
                for event in (
                    event_bundle.get("prewatch_tail_setups") or []
                )
                if isinstance(event, Mapping)
            ],
            "signal_status": str(analysis["signal_status"]),
            "signal_failures": dict(analysis["signal_failures"]),
            "candidate_count": len(candidates),
            "recommendation_level": str(config.get("recommendation_level", "L0")).upper(),
            "l0_signal_bundle": dict(analysis.get("l0_signal_bundle") or {}),
            "l0_watch_bundle": dict(analysis.get("l0_watch_bundle") or {}),
            "l0_end_state_proposal": dict(analysis.get("l0_end_state_proposal") or {}),
            "candidates": candidates,
            "coverage": dict(analysis["coverage"]),
            "duration_seconds": round(
                (datetime.now() - started_at).total_seconds(), 3
            ),
        }
    except OfficialAnalysisError as exc:
        failure_code, failure_class = _exception_failure_code(exc)
        return {
            "symbol": meta.symbol,
            "name": meta.name,
            "ok": False,
            "reason": str(exc),
            "failure_code": failure_code,
            "failure_class": failure_class,
            "official_failure_diagnostics": build_official_failure_diagnostics(
                meta.symbol, exc, stage="official_analysis"
            ),
            "requested_trade_date": requested_trade_date,
            "market_data_date": "",
            "candidates": [],
            "duration_seconds": round(
                (datetime.now() - started_at).total_seconds(), 3
            ),
            "traceback": traceback.format_exc(),
        }
    except Exception as exc:
        failure_code, failure_class = _exception_failure_code(exc)
        return {
            "symbol": meta.symbol,
            "name": meta.name,
            "ok": False,
            "reason": str(exc),
            "failure_code": failure_code,
            "failure_class": failure_class,
            "official_failure_diagnostics": build_official_failure_diagnostics(
                meta.symbol, exc, stage="scan_symbol"
            ),
            "requested_trade_date": requested_trade_date,
            "market_data_date": "",
            "candidates": [],
            "duration_seconds": round(
                (datetime.now() - started_at).total_seconds(), 3
            ),
            "traceback": traceback.format_exc(),
        }


def _candidate_sort_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
    bucket_order = {"confirmed": 0, "watch": 1}
    side_order = {"buy": 0, "sell": 1}
    dt = parse_datetime(item.get("event_time"))
    stock_l0 = item.get("recommendation_basis") == "authoritative_l0_movement_centers"
    gap = item.get("entry_gap_pct")
    return (
        bucket_order.get(str(item.get("candidate_bucket")), 9),
        side_order.get(str(item.get("side")), 9),
        abs(float(gap)) if stock_l0 and isinstance(gap, (int, float)) else math.inf if stock_l0 else 0,
        _as_int((item.get("freshness") or {}).get("event_age_bars")) if stock_l0 else 0,
        -(int(dt.timestamp()) if dt is not None else 0),
        str(item.get("symbol") or ""),
        str(item.get("bsp_code") or ""),
        str(item.get("event_id") or ""),
    )


def _select_candidates(
    candidates: Sequence[Mapping[str, Any]],
    *,
    confirmed_limit: int,
    watch_limit: int,
    include_sides: Sequence[str],
    include_bsp_codes: Sequence[str] | None = None,
    limit_per_bsp_code: bool = False,
    deduplicate_stocks_per_bsp_code: bool = False,
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    normalized_sides = [
        side
        for side in ("buy", "sell")
        if side in {str(item).lower() for item in include_sides}
    ]
    allowed_codes = set(include_bsp_codes) if include_bsp_codes is not None else None
    code_groups = list(include_bsp_codes or SUPPORTED_BSP_CODES) if limit_per_bsp_code else [None]
    for side in normalized_sides:
        for bucket, limit in (
            ("confirmed", confirmed_limit),
            ("watch", watch_limit),
        ):
            for code in code_groups:
                group = sorted(
                    (
                        dict(item)
                        for item in candidates
                        if str(item.get("side")) == side
                        and str(item.get("candidate_bucket")) == bucket
                        and (allowed_codes is None or str(item.get("bsp_code")) in allowed_codes)
                        and (code is None or str(item.get("bsp_code")) == code)
                    ),
                    key=_candidate_sort_key,
                )
                if deduplicate_stocks_per_bsp_code:
                    unique = {}
                    for item in group:
                        unique.setdefault((str(item.get("symbol")), str(item.get("bsp_code"))), item)
                    group = list(unique.values())
                selected.extend(group[: max(0, int(limit))])
    selected.sort(key=_candidate_sort_key)
    rank_by_group: dict[tuple[str, ...], int] = {}
    for item in selected:
        group_key = (
            str(item.get("side") or ""),
            str(item.get("candidate_bucket") or ""),
        )
        if limit_per_bsp_code:
            group_key += (str(item.get("bsp_code") or ""),)
        rank_by_group[group_key] = rank_by_group.get(group_key, 0) + 1
        item["rank"] = rank_by_group[group_key]
    return selected


def _classify_scan_failure(result: Mapping[str, Any]) -> str:
    """Classify only operationally transient failures for retry/gating."""
    if result.get("ok") is True:
        return "ok"
    explicit = str(result.get("failure_class") or result.get("failure_code") or "").strip().lower()
    if explicit in {"transient", "deterministic", "unknown"}:
        return explicit
    if explicit in {"tdx_transport", "transient_io", "transient_fetch"}:
        return "transient"
    if explicit in {
        "official_contract", "official_analysis_error", "offline_cache_miss",
        "invalid_cached_kline_time", "market_session_not_closed_in_data",
        "requested_trade_date_not_available", "symbol_filtered", "no_data",
        "invalid_kline",
        "no_kline_rows_fetched",
    }:
        return "deterministic"
    if "transient" in explicit or explicit in {"timeout", "network_error", "fetch_error"}:
        return "transient"
    if "unknown" in explicit:
        return "unknown"
    reason = str(result.get("reason") or "").lower()
    if not reason:
        return "unknown"
    if "unknown" in reason or "unclassified" in reason:
        return "unknown"
    deterministic_markers = (
        "invalid", "offline", "no_closed", "session", "requested_trade_date",
        "symbol_filtered", "contract", "malformed", "kline_count_below",
    )
    if any(marker in reason for marker in deterministic_markers):
        return "deterministic"
    transient_markers = (
        "timeout", "timed out", "temporar", "connection", "network",
        "tdx hosts", "rate limit", "too many requests", "http 5",
        "502", "503", "504", "reset by peer",
        "no route", "dns", "rust_l0_timeout", "rust_l0", "rust process", "seg_runner", "transient_fetch",
    )
    if any(marker in reason for marker in transient_markers):
        return "transient"
    return "unknown"


def _configured_attempts(config: Mapping[str, Any]) -> int:
    value = config.get(
        "scan_max_attempts",
        config.get(
            "scan_retry_attempts",
            config.get("scan_retry_count", config.get("retry_attempts", config.get("scan_retry", 1))),
        ),
    )
    attempts = _as_int(value, 1)
    if attempts < 1 or attempts > 5:
        raise ValueError("scan_max_attempts must be bounded to 1..5")
    return attempts


def _progress(callback: Callable[..., Any] | None, payload: Mapping[str, Any]) -> None:
    if callback is None:
        return
    data = dict(payload)
    try:
        callback(data)
    except TypeError:
        try:
            callback(**data)
        except TypeError:
            callback(data.get("symbol", ""), data.get("attempt", 0), data.get("result"))


def _scan_one_with_retry(
    *,
    stock: Any,
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None,
    progress_callback: Callable[..., Any] | None,
) -> dict[str, Any]:
    max_attempts = _configured_attempts(config)
    try:
        backoff = float(config.get("scan_retry_backoff_seconds", 0.0) or 0.0)
        backoff_max = float(config.get("scan_retry_backoff_max_seconds", 60.0) or 60.0)
    except (TypeError, ValueError) as exc:
        raise ValueError("scan retry backoff must be numeric") from exc
    if not math.isfinite(backoff) or not math.isfinite(backoff_max) or backoff < 0 or backoff_max < 0 or backoff > 60 or backoff_max > 300:
        raise ValueError("scan retry backoff must be bounded (base<=60s,max<=300s)")
    backoff_max = max(backoff, backoff_max)
    history: list[dict[str, Any]] = []
    last: dict[str, Any] = {}
    symbol = str(stock.get("symbol") or stock.get("code") or "") if isinstance(stock, Mapping) else str(getattr(stock, "symbol", "") or "")
    for attempt in range(1, max_attempts + 1):
        _progress(progress_callback, {"event": "scan_started", "symbol": symbol, "attempt": attempt, "attempts": max_attempts})
        try:
            last = dict(scan_symbol(stock=stock, config=config, fetcher=fetcher))
        except Exception as exc:  # defensive: worker implementations should return a result
            failure_code, failure_class = _exception_failure_code(exc)
            last = {
                "symbol": symbol,
                "ok": False,
                "reason": str(exc),
                "failure_code": failure_code,
                "failure_class": failure_class,
                "candidates": [],
            }
        failure_class = _classify_scan_failure(last)
        history.append({
            "attempt": attempt,
            "ok": last.get("ok") is True,
            "reason": str(last.get("reason") or ""),
            "failure_class": failure_class,
        })
        if last.get("ok") is True or failure_class != "transient" or attempt >= max_attempts:
            break
        if backoff:
            time.sleep(min(backoff_max, backoff * (2 ** (attempt - 1))))
    last["attempt_history"] = history
    last["scan_attempts"] = len(history)
    last["failure_class"] = _classify_scan_failure(last)
    last.setdefault("failure_code", last["failure_class"])
    _progress(progress_callback, {"event": "scan_finished", "symbol": symbol, "attempt": len(history), "ok": last.get("ok") is True, "failure_class": last["failure_class"], "result": last})
    return last


def _l0_screening_summary(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Explain the stock L0 funnel; rejection reasons may overlap."""
    from collections import Counter

    by_code: dict[str, Any] = {}
    for code in ("1B", "3B"):
        events = [event for row in results if row.get("ok") is True
                  for event in (row.get("l0_signal_bundle") or {}).get("events") or []
                  if event.get("bsp_code") == code]
        observations = [dict(event, symbol=row.get("symbol"), name=row.get("name"),
                             snapshot_evaluated_at=row.get("snapshot_evaluated_at"),
                             market_as_of=row.get("market_data_time"))
                        for row in results if row.get("ok") is True
                        for event in (row.get("l0_watch_bundle") or {}).get("events") or []
                        if event.get("bsp_code") == code]
        unconfirmed = [event for row in results if row.get("ok") is True
                       for event in (row.get("l0_signal_bundle") or {}).get("unconfirmed_events") or []
                       if event.get("bsp_code") == code]
        by_code[code] = {
            "historical_morphology_count": len(events),
            "eligible_count": sum(event.get("recommendation_status") == "eligible" for event in events),
            "status_counts": dict(Counter(str(event.get("recommendation_status") or "unknown") for event in events)),
            "exclusion_reason_counts": dict(Counter(reason for event in events
                for reason in (event.get("freshness") or {}).get("reasons") or [])),
            "forming_observation_count": len(observations),
            "aged_out_at_completion_evidence_count": sum(
                (event.get("freshness") or {}).get("aged_out_at_completion_evidence") is True for event in events),
            "forming_observation_supported": code == "1B",
            "forming_observations": observations,
            "unconfirmed_event_count": len(unconfirmed),
            "preconfirmation_reason_counts": dict(Counter(
                reason for event in unconfirmed
                for reason in (event.get("stock_screening") or {}).get("reasons") or [])),
        }
        stages: Counter[str] = Counter()
        for row in results:
            if row.get("ok") is True:
                stages.update(((row.get("l0_signal_bundle") or {}).get("funnel_counts") or {}).get(code) or {})
        by_code[code]["stage_counts"] = dict(stages)
        by_code[code]["event_confirmation_verified_count"] = sum(
            (event.get("stock_v40_event_evidence") or {}).get("verified") is True
            for event in events)
        if code == "1B":
            by_code[code]["internal_divergence_status_counts"] = dict(Counter(
                str((event.get("internal_divergence")
                     or (event.get("stock_screening") or {}).get("internal_divergence") or {}).get("status")
                    or "INSUFFICIENT_EVIDENCE") for event in [*events, *unconfirmed]))
    return {"schema_version": "a_share_l0_screening_summary_v2", "by_code": by_code,
            "rejection_reasons_overlap": True,
            "observation_completion_required": False,
            "event_confirmation_required": True,
            "discovery_time_policy": "persisted_actual_processed_prefix_observation_no_historical_backfill",
            "confirmation_expiry_clock": "closed_5M_trading_bars"}


def _l0_end_observation_summary(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    events, ended, predictions, segment_ends, internal, ended_internal = [], [], [], [], [], []
    for row in results:
        if row.get("ok") is not True:
            continue
        observations = (row.get("l0_watch_bundle") or {}).get("end_observations") or {}
        for key, target in (("events", events), ("ended_events", ended),
                            ("divergence_predictions", predictions), ("segment_end_evidence", segment_ends),
                            ("prediction_candidates", internal), ("ended_predictions", ended_internal)):
            target.extend(dict(event, symbol=row.get("symbol"), name=row.get("name"))
                          for event in observations.get(key) or [])
    return {"events": events, "ended_events": ended,
            "prediction_candidates": internal, "ended_predictions": ended_internal,
            "internal_prediction_count": len(internal),
            "internal_prediction_kind_counts": {kind: sum(e.get("prediction_kind") == kind for e in internal)
                                                for kind in ("TREND_DIVERGENCE", "CONSOLIDATION_DIVERGENCE",
                                                             "CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE")},
            "divergence_predictions": predictions, "segment_end_evidence": segment_ends,
            "structure_prediction_count": len(predictions),
            "current_native_end_confirmed_count": sum(e.get("confirmed") is True for e in segment_ends),
            "stage_counts": {stage: sum(e.get("stage") == stage for e in events)
                             for stage in ("END_CANDIDATE", "BOTTOM_FRACTAL", "BREAKOUT", "RETEST_HOLDS")},
            "active_count": len(events), "ended_count": len(ended), "formal_bsp": False}


def run_daily_scan(
    *,
    stocks: Sequence[Any],
    config: Mapping[str, Any],
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    progress_callback: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    started_at = datetime.now()
    max_workers = max(1, _as_int(config.get("max_workers"), 4))
    executor_mode = str(config.get("executor") or "process").strip().lower()
    results: list[dict[str, Any]] = []

    callback = progress_callback or (config.get("progress_callback") if callable(config.get("progress_callback")) else None)
    if max_workers == 1:
        results = [
            _scan_one_with_retry(stock=stock, config=config, fetcher=fetcher, progress_callback=callback)
            for stock in stocks
        ]
        actual_executor = "serial"
    else:
        executor_cls = (
            ProcessPoolExecutor
            if executor_mode == "process" and fetcher is None and (
                str(config.get("executor") or "").strip().lower() == "process"
                or (callback is None and _configured_attempts(config) <= 1))
            else ThreadPoolExecutor
        )
        actual_executor = (
            "process" if executor_cls is ProcessPoolExecutor else "thread"
        )
        with executor_cls(max_workers=max_workers) as executor:
            # Retry stays inside the worker.  A local callback is never
            # pickled; the parent reports terminal results and their full
            # attempt history, preserving the same coverage accounting.
            process_mode = executor_cls is ProcessPoolExecutor
            worker_config = dict(config)
            if process_mode:
                worker_config.pop("progress_callback", None)
            future_symbols: dict[Any, str] = {}
            futures = [
                executor.submit(
                    _scan_one_with_retry,
                    stock=stock,
                    config=dict(worker_config),
                    fetcher=fetcher,
                    progress_callback=None if process_mode else callback,
                )
                for stock in stocks
            ]
            for future, stock in zip(futures, stocks):
                symbol = str(stock.get("symbol") or stock.get("code") or "") if isinstance(stock, Mapping) else str(getattr(stock, "symbol", "") or "")
                future_symbols[future] = symbol
            for future in as_completed(futures):
                try:
                    result = dict(future.result())
                    results.append(result)
                except Exception as exc:
                    result = {"symbol": future_symbols.get(future, ""), "ok": False, "reason": f"worker_unknown: {type(exc).__name__}", "failure_code": "unknown", "failure_class": "unknown", "candidates": []}
                    results.append(result)
                if process_mode:
                    _progress(callback, {"event": "scan_finished", "symbol": future_symbols.get(future, ""),
                        "attempt": result.get("scan_attempts", 1), "ok": result.get("ok") is True,
                        "failure_class": result.get("failure_class"), "result": result})

    results.sort(key=lambda item: str(item.get("symbol") or ""))
    all_candidates = [
        dict(candidate)
        for result in results
        for candidate in (result.get("candidates") or [])
        if isinstance(candidate, Mapping)
    ]
    sell_signals = [dict(candidate) for candidate in all_candidates
                    if candidate.get("side") == "sell"
                    and candidate.get("candidate_bucket") == "confirmed"
                    and (candidate.get("signal_confirmed") is True or candidate.get("bsp_code") == "3S")]
    sell_signals.sort(key=lambda item: (str(item.get("confirmation_time") or ""), str(item.get("symbol") or "")), reverse=True)
    for rank, candidate in enumerate(sell_signals, 1): candidate["rank"] = rank
    formal_signals = [
        dict(candidate)
        for candidate in all_candidates
        if candidate.get("candidate_bucket") == "confirmed"
        and candidate.get("signal_kind") == "divergence_fractal"
        and candidate.get("signal_confirmed") is True
        and candidate.get("bsp_code") in SUPPORTED_BSP_CODES
    ]
    formal_signals.sort(
        key=lambda item: (
            str(item.get("signal_time") or item.get("confirmation_time") or ""),
            str(item.get("bsp_code") or ""),
            str(item.get("symbol") or ""),
        ),
        reverse=True,
    )
    for rank, candidate in enumerate(formal_signals, 1):
        candidate["rank"] = rank
    include_sides = config.get("include_sides") or ["buy", "sell"]
    if isinstance(include_sides, str):
        include_sides = [
            item.strip() for item in include_sides.split(",") if item.strip()
        ]
    include_codes = config.get("include_bsp_codes")
    if include_codes is not None:
        if isinstance(include_codes, str):
            include_codes = [value.strip() for value in include_codes.split(",") if value.strip()]
        if not isinstance(include_codes, (list, tuple)) or not include_codes:
            raise ValueError("include_bsp_codes must be a nonempty list of supported codes")
        include_codes = list(dict.fromkeys(str(code).upper() for code in include_codes))
        if any(code not in SUPPORTED_BSP_CODES for code in include_codes):
            raise ValueError("include_bsp_codes contains unsupported BSP codes")
    selected = _select_candidates(
        all_candidates,
        confirmed_limit=max(0, _as_int(config.get("top_n"), 20)),
        watch_limit=max(0, _as_int(config.get("watch_n"), 80)),
        include_sides=list(include_sides),
        include_bsp_codes=include_codes,
        limit_per_bsp_code=bool(config.get("limit_per_bsp_code", False)),
        deduplicate_stocks_per_bsp_code=bool(config.get("deduplicate_stocks_per_bsp_code", False)),
    )
    success_count = sum(1 for item in results if item.get("ok") is True)
    failure_count = len(results) - success_count
    success_ratio = (
        success_count / len(results) if results else 0.0
    )
    try:
        minimum_success_ratio = float(
            config.get("min_success_ratio", 0.95)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("min_success_ratio must be numeric") from exc
    if not 0.0 <= minimum_success_ratio <= 1.0:
        raise ValueError("min_success_ratio must be between 0 and 1")
    max_failure_raw = config.get("max_failure_count")
    max_failure_count = (
        None
        if max_failure_raw in {None, ""}
        else max(0, _as_int(max_failure_raw))
    )
    failure_classes = {
        "ok": success_count,
        "transient": sum(1 for item in results if item.get("ok") is not True and str(item.get("failure_class") or _classify_scan_failure(item)) == "transient"),
        "deterministic": sum(1 for item in results if item.get("ok") is not True and str(item.get("failure_class") or _classify_scan_failure(item)) == "deterministic"),
        "unknown": sum(1 for item in results if item.get("ok") is not True and str(item.get("failure_class") or _classify_scan_failure(item)) == "unknown"),
    }
    retry_exhausted_count = sum(
        1 for item in results
        if item.get("ok") is not True
        and str(item.get("failure_class") or _classify_scan_failure(item)) == "transient"
        and len(item.get("attempt_history") or []) > 1
    )
    expected_stock_raw = config.get("expected_stock_count")
    expected_stock_count = None if expected_stock_raw in {None, ""} else max(0, _as_int(expected_stock_raw))
    symbols = [str(item.get("symbol") or item.get("code") or "") if isinstance(item, Mapping) else str(getattr(item, "symbol", "") or "") for item in stocks]
    unique_stock_count = len({item for item in symbols if item})
    expected_count_passed = expected_stock_count is None or (len(stocks) == expected_stock_count and unique_stock_count == expected_stock_count)
    strict_gate = bool(config.get("strict_production_gate")) or expected_stock_count is not None
    deterministic_ratio = failure_classes["deterministic"] / len(results) if results else 1.0
    transient_ratio = failure_classes["transient"] / len(results) if results else 1.0
    deterministic_limit = float(config.get("max_deterministic_failure_ratio", 0.03)) if strict_gate else None
    transient_limit = float(config.get("max_transient_failure_ratio", 0.005)) if strict_gate else None
    ratio_passed = (
        not strict_gate
        or (deterministic_ratio <= float(deterministic_limit) and transient_ratio <= float(transient_limit) and failure_classes["unknown"] == 0)
    )
    coverage_passed = bool(
        results
        and success_ratio >= minimum_success_ratio
        and (
            max_failure_count is None
            or failure_count <= max_failure_count
        )
        and expected_count_passed
        and ratio_passed
    )
    status = (
        "failed"
        if results and success_count == 0
        else "blocked"
        if not coverage_passed
        else "partial"
        if failure_count
        else "ok"
    )
    finished_at = datetime.now()
    return {
        "schema_version": "a_share_official_bsp_scan_v1",
        "status": status,
        "official_engine": OFFICIAL_ENGINE,
        "bsp_rules_revision": BSP_RULES_REVISION,
        "requested_trade_date": str(
            config.get("end_date") or started_at.strftime("%Y-%m-%d")
        ),
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_seconds": round(
            (finished_at - started_at).total_seconds(), 3
        ),
        "stock_count": len(stocks),
        "success_count": success_count,
        "failure_count": failure_count,
        "failure_class_counts": failure_classes,
        "retry_exhausted_count": retry_exhausted_count,
        "success_ratio": round(success_ratio, 6),
        "publishable": coverage_passed,
        "coverage_gate": {
            "passed": coverage_passed,
            "min_success_ratio": minimum_success_ratio,
            "max_failure_count": max_failure_count,
            "expected_stock_count": expected_stock_count,
            "actual_stock_count": len(stocks),
            "unique_stock_count": unique_stock_count,
            "expected_count_passed": expected_count_passed,
            "strict_production_gate": strict_gate,
            "deterministic_failure_ratio": round(deterministic_ratio, 6),
            "transient_failure_ratio": round(transient_ratio, 6),
            "max_deterministic_failure_ratio": deterministic_limit,
            "max_transient_failure_ratio": transient_limit,
            "unknown_failure_count": failure_classes["unknown"],
            "failure_classes": failure_classes,
            "deterministic_failure_count": failure_classes["deterministic"],
            "transient_failure_count": failure_classes["transient"],
            "retry_exhausted_count": retry_exhausted_count,
            "classification": "pass" if coverage_passed else (
                "deterministic_failures" if failure_classes["deterministic"] else "transient_failures" if failure_classes["transient"] else "unknown_failures" if failure_classes["unknown"] else "coverage_mismatch"
            ),
            "reason": "coverage_ok" if coverage_passed else (
                "deterministic_failures" if failure_classes["deterministic"] else "transient_failures" if failure_classes["transient"] else "unknown_failures" if failure_classes["unknown"] else "coverage_mismatch"
            ),
        },
        "candidate_count": len(all_candidates),
        "recommendation_level": str(config.get("recommendation_level", "L0")).upper(),
        "include_bsp_codes": include_codes,
        "limit_per_bsp_code": bool(config.get("limit_per_bsp_code", False)),
        "selected_count": len(selected),
        "analysis_lane_counts": {
            "historical_morphology": sum(
                _as_int(result.get("historical_morphology_event_count"))
                for result in results
                if result.get("ok") is True
            ),
            "current_growth": sum(
                _as_int(result.get("official_event_count"))
                for result in results
                if result.get("ok") is True
            ),
            "watch": sum(
                _as_int(result.get("prospective_tail_setup_count"))
                for result in results
                if result.get("ok") is True
            ),
            "prewatch": sum(
                _as_int(result.get("prewatch_tail_setup_count"))
                for result in results
                if result.get("ok") is True
            ),
        },
        "counts": {
            f"{side}_{bucket}": sum(
                1
                for item in selected
                if item.get("side") == side
                and item.get("candidate_bucket") == bucket
            )
            for side in ("buy", "sell")
            for bucket in ("confirmed", "watch")
        },
        "executor": actual_executor,
        "coverage": dict(DEFAULT_COVERAGE),
        "l0_screening_summary": _l0_screening_summary(results),
        "l0_end_observation_summary": _l0_end_observation_summary(results),
        "candidates": selected,
        "formal_signals": formal_signals,
        "sell_signals": sell_signals,
        "results": results,
    }


__all__ = [
    "DEFAULT_COVERAGE",
    "OFFICIAL_ENGINE",
    "OFFICIAL_FAILURE_DIAGNOSTICS_SCHEMA",
    "OfficialAnalysisError",
    "TransientFetchError",
    "analyze_official_snapshot",
    "build_official_failure_diagnostics",
    "extract_daily_candidates",
    "official_failure_diagnostics",
    "run_daily_scan",
    "_classify_scan_failure",
    "scan_symbol",
]
