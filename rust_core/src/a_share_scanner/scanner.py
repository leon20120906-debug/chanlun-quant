from __future__ import annotations

import json
import os
import tempfile
import traceback
import time
import math
from copy import deepcopy
from contextlib import nullcontext
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from chan_bsp.events import BSP_RULES_REVISION
from chan_recursive_engine.a_share.baostock_fallback import (
    BaoStockSessionNotUpdatedError,
    BaoStockTransportError,
)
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
from chan_recursive_engine.pipeline import l0_whole_priority
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization
from mt5_sync_support.closed_bars import period_delta
from mt5_sync_support.higher_level import build_sidepath_signal_payloads
from mt5_sync_support.runtime import run_rust_l0

from .position_ledger import filter_publishable_candidates, load_position_ledger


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
            # A typed, verified WATCH prediction makes no formal second-class
            # claim. Contradictory formal flags still take the original gate.
            from .l0_predictions import prediction_event_verified
            if prediction_event_verified(value):
                return found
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


_STRUCTURAL_HISTORY_TAIL_REASONS = {
    "no_hard_clean_structural_completion_path_in_source_closure",
    "verified_source_closure_scope_unresolved",
}


def _structural_history_recovery_trigger(
    exc: OfficialAnalysisError,
) -> dict[str, str] | None:
    context = dict(getattr(exc, "failure_context", {}) or {})
    contract = context.get("contract_validation")
    tail_windows = context.get("tail_windows")
    if not isinstance(contract, Mapping) or not isinstance(tail_windows, Mapping):
        return None
    errors = [str(item) for item in contract.get("errors") or []]
    if contract.get("passed") is True:
        return None
    for level, raw_window in tail_windows.items():
        if not isinstance(raw_window, Mapping):
            continue
        status = str(raw_window.get("status") or raw_window.get("tail_status") or "")
        reason = str(raw_window.get("reason") or raw_window.get("tail_reason") or "")
        if status == "scope_unresolved" and reason in _STRUCTURAL_HISTORY_TAIL_REASONS:
            marker = f"{level}: V26 tail window unresolved: scope_unresolved: {reason}"
            if any(marker in error for error in errors):
                return {"level": str(level), "status": status, "reason": reason}
    return None


def _structural_history_recovery_lookback_days(
    config: Mapping[str, Any],
    current_lookback_days: int,
) -> int:
    recovery_days = _as_int(
        config.get("structural_history_recovery_lookback_days"), 0
    )
    if recovery_days <= current_lookback_days:
        return 0
    rule = dict(l0_whole_priority.rule_configuration())
    if (
        str(rule.get("ruleset") or "") != "ver9"
        or str(rule.get("endpoint_policy") or "") != "legacy_compatible"
        or str(os.environ.get("CHAN_INCREMENTAL_SCOPE") or "").strip().lower()
        != "off"
        or str(config.get("base_level") or "5M").upper() != "5M"
        or str(config.get("market") or "cn_sh_sz").lower()
        not in {"cn", "cn_sh_sz", "sh_sz"}
    ):
        return 0
    return recovery_days


def _upper_structural_history_recovery_settings(
    config: Mapping[str, Any],
    current_lookback_days: int,
) -> tuple[int, int]:
    upper_days = _as_int(
        config.get("upper_structural_history_recovery_lookback_days"), 0
    )
    upper_max_bars = _as_int(
        config.get("upper_structural_history_recovery_max_bars"), 0
    )
    configured_max_bars = max(1, _as_int(config.get("max_bars"), 20_000))
    if (
        upper_days <= current_lookback_days
        or upper_max_bars <= configured_max_bars
    ):
        return 0, 0
    return upper_days, upper_max_bars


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
    if isinstance(exc, BaoStockTransportError):
        return "baostock_transport", "transient"
    if isinstance(exc, BaoStockSessionNotUpdatedError):
        return "baostock_session_not_updated", "transient"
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


def _buy_chart_snapshot(
    *, symbol: str, base_level: str, rows: Sequence[Mapping[str, Any]],
    bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep display geometry from this analysis, without another calculation."""
    report = next((item.get("payload") or {}
                   for item in (bundle.get("analysis_report") or {}).get("levels") or []
                   if item.get("level") == "L0"), {})
    l1_report = next((item.get("payload") or {}
                      for item in (bundle.get("analysis_report") or {}).get("levels") or []
                      if item.get("level") == "L1"), {})
    levels = dict(bundle.get("levels") or {})
    centers_by_level = dict(bundle.get("centers_by_level") or {})
    preview_by_level = dict(
        dict(bundle.get("mt5_combined_display") or {}).get("preview_segments") or {}
    )
    terminal = rust_payload.get("terminal_source") or {}
    geometry_fields = (
        "idx", "t1", "t2", "p1", "p2", "low", "high", "direction", "is_sure",
        "begin_idx", "end_idx", "begin_bar_idx", "end_bar_idx", "is_virtual",
        "constituent_stroke_indices", "source_root_l0_segment_indices",
    )

    def geometry(source: Mapping[str, Any]) -> dict[str, Any]:
        return {key: source[key] for key in geometry_fields if key in source}

    native_by_geometry = {
        (item.get("t1"), item.get("t2"), item.get("p1"), item.get("p2")): item
        for item in terminal.get("segments") or []
    }
    from .internal_prediction import analyze_internal_prediction
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    by_stroke_idx = {item["idx"]: item for item in terminal.get("strokes") or []}
    macd_rows = compute_macd_rows(rows)
    internal_by_native_idx = {}
    for native in terminal.get("segments") or []:
        members = native.get("constituent_stroke_indices") or []
        if not members or any(index not in by_stroke_idx for index in members):
            continue
        internal = analyze_internal_prediction(
            strokes=[by_stroke_idx[index] for index in members], rows=rows,
            parent=native, symbol=symbol, macd_rows=macd_rows,
        )
        internal_by_native_idx[str(native["idx"])] = {
            key: internal[key] for key in (
                "model", "status", "reasons", "source_binding", "centers",
                "intercenter_connectors", "current_terminal_interval",
                "strict_lower_level_trend_claimed", "classifier_calls",
            ) if key in internal
        }
    segments = []
    for index, raw in enumerate(rust_payload.get("segments") or [], 1):
        native = native_by_geometry.get(
            (raw.get("t1"), raw.get("t2"), raw.get("p1"), raw.get("p2")), {}
        )
        segments.append({**geometry(native), **geometry(raw), "idx": index,
                         "native_idx": native.get("idx")})
    l1_centers_payload = centers_by_level.get("L1") or []
    if isinstance(l1_centers_payload, Mapping):
        l1_centers_payload = l1_centers_payload.get("centers") or []
    return {
        "schema_version": "a_share_buy_chart_snapshot_v1",
        "symbol": symbol,
        "base_level": base_level,
        "recommendation_level": "L1",
        "rule_version": report.get("rule_version") or l0_whole_priority.RULE_VERSION,
        "market_data_time": rows[-1].get("closed_at") or rows[-1].get("time"),
        "klines": [
            {"time": row.get("closed_at") or row.get("time"),
             **{key: row[key] for key in ("open", "high", "low", "close", "volume") if key in row}}
            for row in rows
        ],
        "segments": segments,
        "strokes": [geometry(item) for item in terminal.get("strokes") or []],
        "atoms": [geometry(item) for item in report.get("segments") or []],
        "units": [
            {key: item[key] for key in (
                "unit_id", "unit_type", "completion_state", "direction", "is_sure",
                "start_seg_idx", "end_seg_idx", "segment_indices", "start_price", "end_price",
            ) if key in item}
            for item in report.get("final_units") or []
        ],
        "centers": (bundle.get("centers_by_level") or {}).get("L0") or [],
        "l0_segments": deepcopy(list(dict(levels.get("L0") or {}).get("segments") or [])),
        "l1_segments": deepcopy(list(dict(levels.get("L1") or {}).get("segments") or [])),
        "l1_centers": deepcopy(list(l1_centers_payload)),
        "l1_units": deepcopy(list(l1_report.get("final_units") or [])),
        # This is the producer's existing preview.  Do not reconstruct an
        # endpoint from boundary-pending metadata in the report layer.
        "l1_preview_segments": deepcopy(list(preview_by_level.get("L1") or [])),
        "internal_by_native_idx": internal_by_native_idx,
    }


def _enrich_events_with_stroke_nesting(
    event_payload: dict[str, Any],
    *,
    bundle: Mapping[str, Any],
    terminal_source: Mapping[str, Any] | None,
) -> None:
    if not isinstance(terminal_source, Mapping):
        return
    l0_rows = dict((bundle.get("levels") or {}).get("L0") or {}).get("segments") or []
    l0_by_idx = {
        int(row["idx"]): row
        for row in l0_rows
        if isinstance(row, Mapping) and "idx" in row
    }
    if not l0_by_idx:
        return
    from chan_bsp.events import bsp_event_revision
    from chan_bsp.promoter import _build_stroke_interval_nesting

    def _update_event(ev: dict[str, Any]) -> None:
        loc = ev.get("locator_confirmation")
        if not isinstance(loc, Mapping) or str(loc.get("status") or "") != "CONFIRMED":
            return
        if "stroke_interval_nesting" in loc:
            return
        term_idx = loc.get("terminal_leg_segment_idx")
        try:
            term_leg = l0_by_idx.get(int(term_idx))
        except (TypeError, ValueError):
            term_leg = None
        if term_leg is None:
            return
        loc_dict = dict(loc)
        loc_dict["stroke_interval_nesting"] = _build_stroke_interval_nesting(
            terminal_leg=term_leg,
            terminal_source=terminal_source,
            side=str(ev.get("side") or "").lower(),
        )
        ev["locator_confirmation"] = loc_dict
        ev["event_revision"] = bsp_event_revision(ev)

    for list_key in ("events", "triggered_events"):
        items = event_payload.get(list_key)
        if isinstance(items, list):
            for ev in items:
                if isinstance(ev, dict):
                    _update_event(ev)
    for single_key in ("latest_triggered_event", "latest_local_audit_triggered_event"):
        ev = event_payload.get(single_key)
        if isinstance(ev, dict):
            _update_event(ev)


def _verify_current_second_class_via_prefix_replay(
    *,
    symbol: str,
    base_level: str,
    rows: Sequence[Mapping[str, Any]],
    bundle: Mapping[str, Any],
    validation: Mapping[str, Any],
    event_payload: Mapping[str, Any],
    rust_bin: str | Path,
    rust_timeout_seconds: int,
    bsp_expire_minutes: int,
    cold_full_initialization: bool,
    terminal_source: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Verify current-tail L1 2B/2S via strictly prior closed K-line prefix replay (zero lookahead)."""
    import calendar
    from .causal import CausalObserver

    levels = bundle.get("levels") or {}
    l1_rows = [
        dict(r)
        for r in (dict(levels.get("L1") or {}).get("segments") or [])
        if isinstance(r, Mapping)
    ]
    if len(l1_rows) < 3:
        return None
    cutoff = _as_int(event_payload.get("as_of_root_l0_idx"), -1)
    second_diag = dict(event_payload.get("second_class_diagnostics") or {})
    blocked_count = _as_int(
        second_diag.get("blocked_current_without_realtime_anchor_count"), 0
    )
    anchor_leg, dep_leg, ret_leg = l1_rows[-3], l1_rows[-2], l1_rows[-1]
    ret_roots = [int(x) for x in (ret_leg.get("source_root_l0_segment_indices") or [])]
    tail_is_three_leg_return = bool(
        ret_roots
        and max(ret_roots) == cutoff
        and anchor_leg.get("is_sure") is True
        and dep_leg.get("is_sure") is True
        and ret_leg.get("is_sure") is True
        and str(anchor_leg.get("direction") or "").lower()
        == str(ret_leg.get("direction") or "").lower()
        and str(anchor_leg.get("direction") or "").lower()
        != str(dep_leg.get("direction") or "").lower()
    )
    if blocked_count <= 0 and not tail_is_three_leg_return:
        return None

    anchor_t2 = str(anchor_leg.get("t2") or "").strip()
    if not anchor_t2:
        return None
    anchor_bar_idx = -1
    for idx, bar in enumerate(rows):
        bar_time = str(
            bar.get("closed_at") or bar.get("time") or bar.get("datetime") or ""
        ).strip()
        if bar_time == anchor_t2:
            anchor_bar_idx = idx
            break
    if anchor_bar_idx < 60 or anchor_bar_idx >= len(rows) - 1:
        return None
    warmup_bar_idx = anchor_bar_idx - 1
    safe_symbol = (
        "".join(ch if ch.isalnum() else "_" for ch in str(symbol)).strip("_")
        or "symbol"
    )

    def _run_prefix_bundle(prefix_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
        with tempfile.TemporaryDirectory(prefix=f"chan_causal_{safe_symbol}_") as tmp:
            csv_p = Path(tmp) / f"{safe_symbol}_{str(base_level).upper()}.csv"
            rp = run_rust_l0(
                prefix_rows,
                csv_p,
                str(rust_bin),
                str(base_level).upper(),
                max(1, int(rust_timeout_seconds)),
                reconcile_stale_segments=cold_full_initialization,
            )
        segs = rp.get("segments")
        if not isinstance(segs, list) or not segs:
            return None
        ctx = use_cold_full_initialization(enabled=True) if cold_full_initialization else nullcontext()
        with ctx:
            rb = build_l0_to_l4_delivery(
                segs, symbol=str(symbol), base_level=str(base_level).upper()
            )
        pb = prepare_official_same_level_bundle(rb)
        pv = validate_l0_to_l4_sidepath_bundle(pb)
        if pv.get("passed") is not True:
            return None
        from chan_bsp.bundle import build_official_bsp_event_bundle

        return build_official_bsp_event_bundle(
            bundle=pb,
            symbol=str(symbol),
            base_level=str(base_level).upper(),
            klines=prefix_rows,
            expire_minutes=max(1, int(bsp_expire_minutes)),
            contract_validation=pv,
            bundle_revision=str(pv.get("bundle_revision") or ""),
            _stroke_terminal_source=rp.get("terminal_source") if isinstance(rp.get("terminal_source"), Mapping) else None,
        )

    def _clock_for(prefix_rows: Sequence[Mapping[str, Any]], ev_bundle: Mapping[str, Any], seq: int) -> dict[str, Any]:
        last_time = str(
            prefix_rows[-1].get("closed_at")
            or prefix_rows[-1].get("time")
            or prefix_rows[-1].get("datetime")
            or ""
        ).strip()
        dt = parse_datetime(last_time)
        if dt is None:
            raise ValueError("invalid_prefix_clock_time")
        return {
            "as_of_bar_seq": calendar.timegm(dt.timetuple()),
            "as_of_bar_close_time": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "generation_seq": seq,
            "snapshot_revision": str(ev_bundle.get("snapshot_revision") or ""),
            "rules_revision": BSP_RULES_REVISION,
        }

    try:
        warmup_ev = _run_prefix_bundle(rows[: warmup_bar_idx + 1])
        anchor_ev = _run_prefix_bundle(rows[: anchor_bar_idx + 1])
        if warmup_ev is None or anchor_ev is None:
            return None
        with tempfile.TemporaryDirectory(prefix=f"chan_causal_state_{safe_symbol}_") as state_tmp:
            observer = CausalObserver(
                symbol=str(symbol),
                base_level=str(base_level).upper(),
                state_root=state_tmp,
                strategy={
                    "engine": OFFICIAL_ENGINE,
                    "bsp_rules_revision": BSP_RULES_REVISION,
                    "rule_version": l0_whole_priority.RULE_VERSION,
                },
                enabled=True,
            )
            observer.observe(
                event_bundle=warmup_ev,
                clock=_clock_for(rows[: warmup_bar_idx + 1], warmup_ev, 1),
                warmup=True,
            )
            obs_anchor = observer.observe(
                event_bundle=anchor_ev,
                clock=_clock_for(rows[: anchor_bar_idx + 1], anchor_ev, 2),
                warmup=False,
            )
            snap_anchor = dict(obs_anchor.get("snapshot") or {})
            active_first = [
                dict(r)
                for r in (snap_anchor.get("realtime_first_class_anchor_ledger") or [])
                if str(r.get("state") or r.get("status") or "").upper() == "ACTIVE"
            ]
            active_l0_turn = [
                dict(r)
                for r in (snap_anchor.get("realtime_l0_trend_turn_anchor_ledger") or [])
                if str(r.get("state") or r.get("status") or "").upper() == "ACTIVE"
            ]
            if not active_first and not active_l0_turn:
                return None

            from chan_bsp.bundle import build_official_bsp_event_bundle

            replayed_ev = build_official_bsp_event_bundle(
                bundle=bundle,
                symbol=str(symbol),
                base_level=str(base_level).upper(),
                klines=rows,
                expire_minutes=max(1, int(bsp_expire_minutes)),
                contract_validation=validation,
                bundle_revision=str(validation.get("bundle_revision") or ""),
                first_class_anchor_ledger=active_first,
                l0_trend_turn_anchor_ledger=active_l0_turn,
                _stroke_terminal_source=terminal_source,
            )
            obs_current = observer.observe(
                event_bundle=replayed_ev,
                clock=_clock_for(rows, replayed_ev, 3),
                warmup=False,
            )
            outbox = [
                dict(item)
                for item in (obs_current.get("outbox") or [])
                if isinstance(item, Mapping)
                and str(item.get("bsp_code") or "").upper() in {"2B", "2S"}
            ]
            if obs_current.get("publishable") is not True or not outbox:
                return None
            outbox_by_key = {
                (str(item.get("event_id") or ""), str(item.get("event_revision") or "")): item
                for item in outbox
            }

            def _bind_or_keep(ev: Mapping[str, Any]) -> dict[str, Any] | None:
                code = str(ev.get("bsp_code") or ev.get("bsp_type") or "").upper()
                lane = str(ev.get("analysis_lane") or "").lower()
                if code not in {"2B", "2S"} or lane in _HISTORICAL_LANES:
                    return dict(ev)
                matched = outbox_by_key.get(
                    (str(ev.get("event_id") or ""), str(ev.get("event_revision") or ""))
                )
                if matched is None:
                    return None
                return {
                    **dict(ev),
                    "strategy_fingerprint": matched["strategy_fingerprint"],
                    "online_provenance": dict(matched["online_provenance"]),
                }

            for list_key in ("events", "triggered_events", "prospective_tail_setups", "prewatch_tail_setups"):
                if isinstance(replayed_ev.get(list_key), list):
                    replayed_ev[list_key] = [
                        bound
                        for raw in replayed_ev[list_key]
                        if isinstance(raw, Mapping)
                        and (bound := _bind_or_keep(raw)) is not None
                    ]
            for single_key in ("latest_triggered_event", "latest_local_audit_triggered_event"):
                raw_single = replayed_ev.get(single_key)
                if isinstance(raw_single, Mapping):
                    replayed_ev[single_key] = _bind_or_keep(raw_single)
            replayed_ev["event_count"] = len(replayed_ev.get("events") or [])
            replayed_ev["triggered_count"] = len(replayed_ev.get("triggered_events") or [])
            replayed_ev["causal_observer"] = {
                k: v for k, v in obs_current.items() if k != "snapshot"
            }
            validate_current_second_class_causal_outbox(replayed_ev)
            verified_cov = {
                **dict(DEFAULT_COVERAGE),
                "second_class_complete": True,
                "current_second_class_once_daily_available": True,
                "causal_observer_capability": "enabled",
                "causal_observer_ready": True,
                "current_second_class_publishable": True,
                "causal_online_outbox_count": len(outbox),
            }
            replayed_ev["coverage"] = dict(verified_cov)
            return replayed_ev, verified_cov
    except Exception:
        return None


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
    include_l1_daily_signals: bool = False,
    include_live_endpoint_evidence: bool = False,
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
    rule_config = dict(l0_whole_priority.rule_configuration())
    cold_full_initialization = bool(
        str(rule_config.get("ruleset") or "") == "ver9"
        and str(rule_config.get("endpoint_policy") or "") == "legacy_compatible"
    )
    with tempfile.TemporaryDirectory(prefix=f"chan_a_share_{safe_symbol}_") as temp:
        csv_path = Path(temp) / f"{safe_symbol}_{str(base_level).upper()}.csv"
        rust_payload = run_rust_l0(
            rows,
            csv_path,
            str(rust_bin),
            str(base_level).upper(),
            max(1, int(rust_timeout_seconds)),
            reconcile_stale_segments=cold_full_initialization,
        )

    l0_segments = rust_payload.get("segments")
    if not isinstance(l0_segments, list) or not l0_segments:
        raise OfficialAnalysisError("rust_l0_returned_no_segments")

    build_context = (
        use_cold_full_initialization(enabled=True)
        if cold_full_initialization
        else nullcontext()
    )
    try:
        with build_context:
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
    _enrich_events_with_stroke_nesting(
        event_payload,
        bundle=bundle,
        terminal_source=rust_payload.get("terminal_source")
        if isinstance(rust_payload.get("terminal_source"), Mapping)
        else None,
    )
    active_coverage = dict(DEFAULT_COVERAGE)
    causal_replay = _verify_current_second_class_via_prefix_replay(
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        rows=rows,
        bundle=bundle,
        validation=validation,
        event_payload=event_payload,
        rust_bin=rust_bin,
        rust_timeout_seconds=rust_timeout_seconds,
        bsp_expire_minutes=bsp_expire_minutes,
        cold_full_initialization=cold_full_initialization,
        terminal_source=rust_payload.get("terminal_source")
        if isinstance(rust_payload.get("terminal_source"), Mapping)
        else None,
    )
    if causal_replay is not None:
        event_payload, active_coverage = causal_replay
    # Carry the causal publication gate into the bottom-level candidate
    # adapter.  The default production snapshot is disabled, so a current
    # 2B/2S cannot be smuggled through by calling the adapter directly.
    event_payload.setdefault("coverage", dict(active_coverage))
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
        "coverage": dict(active_coverage),
        "cold_initialization": {
            "enabled": cold_full_initialization,
            "ruleset": str(rule_config.get("ruleset") or ""),
            "endpoint_policy": str(rule_config.get("endpoint_policy") or ""),
            "rule_version": str(rule_config.get("rule_version") or ""),
        },
        "source_scope": {
            "scope": "configured_current_input",
            "first_time": str(
                rows[0].get("closed_at")
                or rows[0].get("time")
                or rows[0].get("datetime")
                or rows[0].get("timestamp")
                or ""
            ),
            "last_time": str(
                rows[-1].get("closed_at")
                or rows[-1].get("time")
                or rows[-1].get("datetime")
                or rows[-1].get("timestamp")
                or ""
            ),
            "input_bar_count": len(rows),
            "rust_l0_segment_count": len(l0_segments),
            "prior_structural_partition_supplied": False,
            "complete_current_rust_output": True,
            "instrument_lifetime_claimed": False,
        },
    }
    if include_l1_daily_signals:
        # Preserve the existing current-2B causal outbox hard gate before the
        # new report adapter sees any L1 event.  Default/L0 library consumers
        # retain their prior behavior.
        _reject_unverified_current_second_class(event_payload)
        from .l1_daily_signals import build_l1_daily_signal_bundle
        result["l1_daily_signal_bundle"] = build_l1_daily_signal_bundle(
            event_bundle=event_payload,
            bundle=bundle,
            rust_payload=rust_payload,
            klines=rows,
            reference_price=rows[-1].get("close"),
            reference_time=(rows[-1].get("closed_at") or rows[-1].get("time")),
        )
    if include_l0_signals:
        from .l0_signals import build_l0_signal_bundle
        from .l0_watch import build_l0_watch_bundle
        observed_at = l0_end_observed_at or datetime.now(_SHANGHAI).isoformat(timespec="microseconds")
        result["l0_signal_bundle"] = build_l0_signal_bundle(
            bundle=bundle, klines=rows, symbol=symbol, base_level=base_level,
            expire_minutes=max(1, int(bsp_expire_minutes)), screening_policy=l0_screening_policy,
            rust_payload=rust_payload,
            previous_signal_state=(l0_end_previous or {}).get("confirmed_signal_state") or {},
            observed_at=observed_at, replay=l0_end_replay, rust_bin=rust_bin,
            cold_full_initialization=cold_full_initialization)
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
            "watch_segments_by_level": bundle.get("watch_segments_by_level") or {},
            "watch_centers_by_level": bundle.get("watch_centers_by_level") or {},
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
    if include_live_endpoint_evidence:
        from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

        terminal = rust_payload.get("terminal_source")
        frontier_time = str(rows[-1].get("time") or "")
        frontier_close = str(rows[-1].get("closed_at") or "")
        normalized_terminal = None
        native_terminal_close = None
        close_time_normalization = None
        evidence_reason = "native_terminal_source_missing"
        if isinstance(terminal, Mapping):
            terminal_time = parse_datetime(terminal.get("as_of_bar_time"))
            row_time = parse_datetime(frontier_time)
            terminal_close = parse_datetime(terminal.get("as_of_close_time"))
            row_close = parse_datetime(frontier_close)
            native_terminal_close = str(terminal.get("as_of_close_time") or "")
            if terminal_time is None or row_time is None or terminal_time != row_time:
                evidence_reason = "native_terminal_bar_end_mismatch"
            elif row_close is None:
                evidence_reason = "stock_5m_closed_at_missing"
            elif row_time != row_close:
                evidence_reason = "stock_5m_end_label_mismatch"
            else:
                normalized_terminal = deepcopy(dict(terminal))
                # TDX stock rows are end-labelled. Bind the Rust frontier to
                # that exact observed close; never retain the generic Rust
                # open-labelled +5M projection as the stock close frontier.
                normalized_terminal["as_of_close_time"] = frontier_close
                close_time_normalization = (
                    "already_exact"
                    if terminal_close == row_close
                    else "tdx_end_label_bound_to_observed_closed_at"
                )
                evidence_reason = "ready"
        result["live_endpoint_evidence"] = {
            "schema_version": "a_share_live_endpoint_evidence_v1",
            "status": "ready" if normalized_terminal is not None else "unavailable",
            "reason": evidence_reason,
            "bar_time_semantics": "end",
            "base_level": str(base_level).upper(),
            "as_of_bar_time": frontier_time,
            "as_of_close_time": frontier_close,
            "native_terminal_as_of_close_time": native_terminal_close,
            "close_time_normalization": close_time_normalization,
            "terminal_source": normalized_terminal,
            "macd_rows": compute_macd_rows(rows),
        }
    chart_events = [
        *(result.get("l1_daily_signal_bundle") or {}).get("formal_signals", []),
        *(result.get("l1_daily_signal_bundle") or {}).get("prediction_signals", []),
        *(result.get("l0_signal_bundle") or {}).get("recommendations", []),
        *(result.get("l0_signal_bundle") or {}).get("predictions", []),
    ]
    if any(event.get("bsp_code") in {"1B", "2B", "3B"} for event in chart_events):
        result["chart_snapshot"] = _buy_chart_snapshot(
            symbol=symbol, base_level=base_level, rows=rows, bundle=bundle,
            rust_payload=rust_payload,
        )
    # Always compute the bounded right-edge 3-dimension live BSP snapshot and
    # keep a compact right-edge stroke window so workbench cache hits retain
    # Step 4/5 stroke & fractal nesting without re-running Rust.
    try:
        from chan_bsp.live_generator import generate_live_bsp_snapshot
        from mt5_sync_support.native_evidence import select_right_edge_native_source

        raw_ts = rust_payload.get("terminal_source") if isinstance(rust_payload, Mapping) else None
        right_edge_ts = None
        if isinstance(raw_ts, Mapping) and raw_ts.get("segments"):
            try:
                right_edge_ts = select_right_edge_native_source(raw_ts, min_segments=16)
            except (TypeError, ValueError):
                right_edge_ts = dict(raw_ts)
        result["right_edge_terminal_source"] = right_edge_ts
        result["live_bsp_snapshot"] = generate_live_bsp_snapshot(
            bundle=bundle,
            klines=rows,
            terminal_source=right_edge_ts,
            symbol=symbol,
            base_level=str(base_level).upper(),
        )
    except Exception as live_exc:
        result["live_bsp_error"] = f"{type(live_exc).__name__}: {live_exc}"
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


def l0_recommendation_candidates(payload: Mapping[str, Any], *, symbol: str, name: str,
                                reference_price: float | None = None,
                                reference_time: str | None = None) -> list[dict[str, Any]]:
    """Project only proven formal terminal-fractal signals into recommendations."""
    from .fractal_bsp import fractal_signal_verified
    from .structural_targets import attach_structural_target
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
        candidates.append(attach_structural_target(
            row, source_event=event, reference_price=reference_price,
            reference_time=reference_time,
        ))
    # Nearer prices rank first within the same stock screening result.  A
    # configured distance limit is enforced by the signal adapter itself.
    candidates.sort(key=lambda row: (abs(float(row.get("entry_gap_pct") or 0)),
                                     float((row.get("freshness") or {}).get("event_age_bars") or 0)))
    return candidates


def l0_prediction_candidates(payload: Mapping[str, Any], *, symbol: str, name: str,
                            reference_price: float | None = None,
                            reference_time: str | None = None) -> list[dict[str, Any]]:
    """Export independently typed predictions without changing formal signals."""
    from .l0_predictions import prediction_event_verified
    from .structural_targets import attach_structural_target
    return [attach_structural_target(
                dict(event, symbol=symbol, name=name, side_label=("买" if event.get("side") == "buy" else "卖"),
                     candidate_bucket_label="预测候选（未正式确认）", target_level="L0"),
                source_event=event, reference_price=reference_price, reference_time=reference_time)
            for event in payload.get("predictions") or []
            if prediction_event_verified(event) and event.get("state") == "WATCH"]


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
    force_full_range_refresh: bool = False,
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
    if force_full_range_refresh:
        if base_level != "5M" or market.lower() not in {"cn", "cn_sh_sz", "sh_sz"}:
            raise OfficialAnalysisError(
                "structural_history_recovery_requires_cn_5m"
            )
        fetched = fetch_symbol_klines(
            symbol=symbol,
            base_level=base_level,
            start_dt=start_dt,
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
            fallback_min_rows=max(
                800, _as_int(config.get("min_kline_count"), 800)
            ),
        )
        minimum = max(800, _as_int(config.get("min_kline_count"), 800))
        if len(fetched) < minimum:
            raise OfficialAnalysisError(
                f"kline_count_below_{minimum}: {len(fetched)}"
            )
        latest_dt = parse_datetime(fetched[-1].get("time")) if fetched else None
        expected_close = (end_dt_exclusive - timedelta(days=1)).replace(
            hour=15, minute=0, second=0, microsecond=0
        )
        if latest_dt != expected_close:
            raise OfficialAnalysisError(
                "structural_history_recovery_session_not_closed_or_updated"
            )
        return fetched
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
        except BaoStockTransportError:
            # Preserve the fallback transport type and its nested primary /
            # fallback evidence for the bounded scanner retry classifier.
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
    if config.get("analysis_enabled") is False:
        raise RuntimeError("A股分析已停用")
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
    history_recovery: dict[str, Any] | None = None
    try:
        base_lookback_days = max(
            1, _as_int(config.get("lookback_days"), 183)
        )
        start_dt, end_dt_exclusive = resolve_scan_dates(
            end_date=requested_trade_date,
            lookback_days=base_lookback_days,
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
        analysis_kwargs: dict[str, Any] = {
            "symbol": meta.symbol,
            "base_level": base_level,
            "klines": closed_rows,
            "rust_bin": str(config.get("rust_bin") or ""),
            "rust_timeout_seconds": max(
                1, _as_int(config.get("rust_timeout_seconds"), 300)
            ),
            "bsp_expire_minutes": max(
                1, _as_int(config.get("bsp_expire_minutes"), 1_440)
            ),
            "require_prospective": _as_int(config.get("watch_n"), 80) > 0,
            "include_l0_signals": str(
                config.get("recommendation_level", "L0")
            ).upper() in {"L0", "L1"} and bool(config.get("include_l0_signals", str(config.get("recommendation_level", "L0")).upper() == "L0" or config.get("l0_screening_policy") is not None)),
            "include_l1_daily_signals": str(
                config.get("recommendation_level", "L0")
            ).upper() == "L1",
            "l0_screening_policy": config.get("l0_screening_policy"),
            "l0_end_previous": end_previous,
            "first_class_anchor_ledger": (
                config.get("first_class_anchor_ledger")
                if isinstance(config.get("first_class_anchor_ledger"), Sequence)
                and not isinstance(config.get("first_class_anchor_ledger"), (str, bytes))
                else None
            ),
        }
        try:
            analysis = analyze_official_snapshot(**analysis_kwargs)
        except OfficialAnalysisError as original_failure:
            trigger = _structural_history_recovery_trigger(original_failure)
            recovery_days = _structural_history_recovery_lookback_days(
                config, base_lookback_days
            )
            if trigger is None or recovery_days <= 0:
                raise
            base_first_time = str(
                closed_rows[0].get("closed_at")
                or closed_rows[0].get("time")
                or ""
            )
            base_last_time = str(
                closed_rows[-1].get("closed_at")
                or closed_rows[-1].get("time")
                or ""
            )
            history_recovery = {
                "schema_version": "a_share_structural_history_recovery_v2",
                "attempt_count": 1,
                "adopted": False,
                "reason": "attempting_expanded_configured_history",
                "trigger": dict(trigger),
                "base_lookback_days": base_lookback_days,
                "recovery_lookback_days": recovery_days,
                "base_input_bar_count": len(closed_rows),
                "minimum_input_bar_count": max(800, minimum),
                "base_first_time": base_first_time,
                "base_last_time": base_last_time,
                "instrument_lifetime_claimed": False,
                "original_failure": {
                    "exception_type": type(original_failure).__name__,
                    "reason": str(original_failure),
                    "failure_context": dict(
                        getattr(original_failure, "failure_context", {}) or {}
                    ),
                },
            }
            recovery_start, recovery_end = resolve_scan_dates(
                end_date=requested_trade_date,
                lookback_days=recovery_days,
            )
            history_recovery["attempts"] = [{
                "attempt": 1,
                "tier": "structural_history_recovery",
                "lookback_days": recovery_days,
                "max_bars": max(1, _as_int(config.get("max_bars"), 20_000)),
                "requested_range": {
                    "start": recovery_start.isoformat(),
                    "end_exclusive": recovery_end.isoformat(),
                },
                "status": "fetching",
            }]
            try:
                expanded_rows = _load_rows(
                    symbol=meta.symbol,
                    config=config,
                    start_dt=recovery_start,
                    end_dt_exclusive=recovery_end,
                    fetcher=fetcher,
                    force_full_range_refresh=True,
                )
            except Exception as recovery_error:
                history_recovery["reason"] = "expanded_fetch_or_validation_failed"
                history_recovery["attempts"][0]["status"] = "fetch_or_validation_failed"
                recovery_error.failure_context = {
                    **dict(getattr(recovery_error, "failure_context", {}) or {}),
                    "history_recovery": dict(history_recovery),
                }
                raise
            expanded_closed_rows = _select_closed_rows(
                expanded_rows,
                base_level=base_level,
                now=config.get("_now")
                if isinstance(config.get("_now"), datetime)
                else None,
                bar_time_semantics=str(
                    config.get("bar_time_semantics") or "end"
                ),
            )
            expanded_first_time = str(
                expanded_closed_rows[0].get("closed_at")
                or expanded_closed_rows[0].get("time")
                or ""
            ) if expanded_closed_rows else ""
            expanded_last_time = str(
                expanded_closed_rows[-1].get("closed_at")
                or expanded_closed_rows[-1].get("time")
                or ""
            ) if expanded_closed_rows else ""
            history_recovery.update(
                expanded_input_bar_count=len(expanded_closed_rows),
                expanded_first_time=expanded_first_time,
                expanded_last_time=expanded_last_time,
            )
            base_first_dt = parse_datetime(base_first_time)
            expanded_first_dt = parse_datetime(expanded_first_time)
            expanded_last_dt = parse_datetime(expanded_last_time)
            base_times = {
                str(row.get("closed_at") or row.get("time") or "")
                for row in closed_rows
            }
            expanded_times = {
                str(row.get("closed_at") or row.get("time") or "")
                for row in expanded_closed_rows
            }
            expanded_provenance = dict(
                getattr(expanded_rows, "provenance", {}) or {}
            )
            allowed_providers = {
                str(config.get("data_source") or "tdx").strip().lower(),
                str(config.get("fallback_data_source") or "").strip().lower(),
            } - {""}
            requested_range = expanded_provenance.get("requested_range") or {}
            source_start = parse_datetime(
                requested_range.get("start")
                if isinstance(requested_range, Mapping) else None
            )
            source_end = parse_datetime(
                requested_range.get("end_exclusive")
                if isinstance(requested_range, Mapping) else None
            )
            adoption_checks = {
                "has_rows": bool(expanded_closed_rows),
                "starts_earlier": bool(base_first_dt and expanded_first_dt
                    and expanded_first_dt < base_first_dt),
                "has_more_rows": len(expanded_closed_rows) > len(closed_rows),
                "minimum_rows_met": len(expanded_closed_rows) >= max(800, minimum),
                "current_session_close": bool(expanded_last_dt
                    and expanded_last_dt.strftime("%Y-%m-%d") == requested_trade_date
                    and expanded_last_dt.strftime("%H:%M:%S") == "15:00:00"),
                "covers_all_base_times": base_times.issubset(expanded_times),
                "source_bound": bool(
                    expanded_provenance.get("provider") in allowed_providers
                    and expanded_provenance.get("price_adjustment") == "unadjusted"
                    and expanded_provenance.get("volume_unit") == "shares"
                    and expanded_provenance.get("bar_time_semantics")
                    == str(config.get("bar_time_semantics") or "end").lower()
                ),
                "full_requested_range_bound": bool(
                    not bool(config.get("refresh", True))
                    or (source_start and source_end
                        and source_start <= recovery_start and source_end >= recovery_end)
                ),
            }
            history_recovery["adoption_checks"] = dict(adoption_checks)
            history_recovery["attempts"][0].update(
                status="analysis_pending" if all(adoption_checks.values()) else "adoption_failed",
                actual_input_bar_count=len(expanded_closed_rows),
                actual_first_time=expanded_first_time,
                actual_last_time=expanded_last_time,
                source_provider=str(expanded_provenance.get("provider") or ""),
                source_requested_range=(
                    dict(requested_range)
                    if isinstance(requested_range, Mapping)
                    else {}
                ),
                adoption_checks=dict(adoption_checks),
            )
            expanded_is_usable = all(adoption_checks.values())
            if not expanded_is_usable:
                history_recovery["reason"] = (
                    "expanded_input_not_earlier_or_larger"
                    if not adoption_checks["starts_earlier"]
                    or not adoption_checks["has_more_rows"]
                    else "expanded_input_failed_adoption_gates"
                )
                original_failure.failure_context = {
                    **dict(
                        getattr(original_failure, "failure_context", {}) or {}
                    ),
                    "history_recovery": dict(history_recovery),
                }
                raise original_failure
            expanded_kwargs = dict(analysis_kwargs)
            expanded_kwargs["klines"] = expanded_closed_rows
            adopted_recovery_days = recovery_days
            try:
                analysis = analyze_official_snapshot(**expanded_kwargs)
            except OfficialAnalysisError as expanded_failure:
                history_recovery["attempts"][0].update(
                    status="analysis_blocked",
                    analysis_failure={
                        "exception_type": type(expanded_failure).__name__,
                        "reason": str(expanded_failure),
                        "failure_context": dict(
                            getattr(expanded_failure, "failure_context", {}) or {}
                        ),
                    },
                )
                upper_trigger = _structural_history_recovery_trigger(expanded_failure)
                upper_days, upper_max_bars = (
                    _upper_structural_history_recovery_settings(
                        config, recovery_days
                    )
                )
                if (
                    upper_trigger is None
                    or upper_trigger.get("level") != "L1"
                    or upper_days <= 0
                    or upper_max_bars <= 0
                ):
                    history_recovery["reason"] = "expanded_analysis_still_blocked"
                    expanded_failure.failure_context = {
                        **dict(
                            getattr(expanded_failure, "failure_context", {}) or {}
                        ),
                        "history_recovery": dict(history_recovery),
                    }
                    raise

                upper_start, upper_end = resolve_scan_dates(
                    end_date=requested_trade_date,
                    lookback_days=upper_days,
                )
                history_recovery.update(
                    attempt_count=2,
                    reason="attempting_upper_expanded_configured_history",
                    upper_trigger=dict(upper_trigger),
                    upper_recovery_lookback_days=upper_days,
                    upper_recovery_max_bars=upper_max_bars,
                )
                history_recovery["attempts"].append({
                    "attempt": 2,
                    "tier": "upper_structural_history_recovery",
                    "lookback_days": upper_days,
                    "max_bars": upper_max_bars,
                    "requested_range": {
                        "start": upper_start.isoformat(),
                        "end_exclusive": upper_end.isoformat(),
                    },
                    "trigger": dict(upper_trigger),
                    "status": "fetching",
                })
                upper_config = dict(config)
                upper_config["max_bars"] = upper_max_bars
                try:
                    upper_rows = _load_rows(
                        symbol=meta.symbol,
                        config=upper_config,
                        start_dt=upper_start,
                        end_dt_exclusive=upper_end,
                        fetcher=fetcher,
                        force_full_range_refresh=True,
                    )
                except Exception as upper_error:
                    history_recovery["reason"] = (
                        "upper_expanded_fetch_or_validation_failed"
                    )
                    history_recovery["attempts"][1]["status"] = (
                        "fetch_or_validation_failed"
                    )
                    upper_error.failure_context = {
                        **dict(
                            getattr(upper_error, "failure_context", {}) or {}
                        ),
                        "history_recovery": dict(history_recovery),
                    }
                    raise

                upper_closed_rows = _select_closed_rows(
                    upper_rows,
                    base_level=base_level,
                    now=config.get("_now")
                    if isinstance(config.get("_now"), datetime)
                    else None,
                    bar_time_semantics=str(
                        config.get("bar_time_semantics") or "end"
                    ),
                )
                upper_first_time = str(
                    upper_closed_rows[0].get("closed_at")
                    or upper_closed_rows[0].get("time")
                    or ""
                ) if upper_closed_rows else ""
                upper_last_time = str(
                    upper_closed_rows[-1].get("closed_at")
                    or upper_closed_rows[-1].get("time")
                    or ""
                ) if upper_closed_rows else ""
                upper_first_dt = parse_datetime(upper_first_time)
                upper_last_dt = parse_datetime(upper_last_time)
                upper_times = {
                    str(row.get("closed_at") or row.get("time") or "")
                    for row in upper_closed_rows
                }
                upper_provenance = dict(
                    getattr(upper_rows, "provenance", {}) or {}
                )
                upper_requested_range = (
                    upper_provenance.get("requested_range") or {}
                )
                upper_source_start = parse_datetime(
                    upper_requested_range.get("start")
                    if isinstance(upper_requested_range, Mapping)
                    else None
                )
                upper_source_end = parse_datetime(
                    upper_requested_range.get("end_exclusive")
                    if isinstance(upper_requested_range, Mapping)
                    else None
                )
                upper_checks = {
                    "has_rows": bool(upper_closed_rows),
                    "starts_earlier_than_recovery": bool(
                        expanded_first_dt and upper_first_dt
                        and upper_first_dt < expanded_first_dt
                    ),
                    "has_more_rows_than_recovery": (
                        len(upper_closed_rows) > len(expanded_closed_rows)
                    ),
                    "minimum_rows_met": (
                        len(upper_closed_rows) >= max(800, minimum)
                    ),
                    "current_session_close": bool(
                        upper_last_dt
                        and upper_last_dt.strftime("%Y-%m-%d")
                        == requested_trade_date
                        and upper_last_dt.strftime("%H:%M:%S") == "15:00:00"
                    ),
                    "covers_all_base_times": base_times.issubset(upper_times),
                    "covers_all_recovery_times": expanded_times.issubset(
                        upper_times
                    ),
                    "source_bound": bool(
                        upper_provenance.get("provider") in allowed_providers
                        and upper_provenance.get("price_adjustment")
                        == "unadjusted"
                        and upper_provenance.get("volume_unit") == "shares"
                        and upper_provenance.get("bar_time_semantics")
                        == str(
                            config.get("bar_time_semantics") or "end"
                        ).lower()
                    ),
                    "full_requested_range_bound": bool(
                        not bool(config.get("refresh", True))
                        or (
                            upper_source_start and upper_source_end
                            and upper_source_start <= upper_start
                            and upper_source_end >= upper_end
                        )
                    ),
                }
                history_recovery.update(
                    upper_expanded_input_bar_count=len(upper_closed_rows),
                    upper_expanded_first_time=upper_first_time,
                    upper_expanded_last_time=upper_last_time,
                    upper_adoption_checks=dict(upper_checks),
                )
                history_recovery["attempts"][1].update(
                    status=(
                        "analysis_pending"
                        if all(upper_checks.values())
                        else "adoption_failed"
                    ),
                    actual_input_bar_count=len(upper_closed_rows),
                    actual_first_time=upper_first_time,
                    actual_last_time=upper_last_time,
                    source_provider=str(upper_provenance.get("provider") or ""),
                    source_requested_range=(
                        dict(upper_requested_range)
                        if isinstance(upper_requested_range, Mapping)
                        else {}
                    ),
                    adoption_checks=dict(upper_checks),
                )
                if not all(upper_checks.values()):
                    history_recovery["reason"] = (
                        "upper_expanded_input_not_earlier_or_larger"
                        if not upper_checks["starts_earlier_than_recovery"]
                        or not upper_checks["has_more_rows_than_recovery"]
                        else "upper_expanded_input_failed_adoption_gates"
                    )
                    expanded_failure.failure_context = {
                        **dict(
                            getattr(expanded_failure, "failure_context", {}) or {}
                        ),
                        "history_recovery": dict(history_recovery),
                    }
                    raise expanded_failure

                upper_kwargs = dict(analysis_kwargs)
                upper_kwargs["klines"] = upper_closed_rows
                try:
                    analysis = analyze_official_snapshot(**upper_kwargs)
                except OfficialAnalysisError as upper_failure:
                    history_recovery["reason"] = (
                        "upper_expanded_analysis_still_blocked"
                    )
                    history_recovery["attempts"][1].update(
                        status="analysis_blocked",
                        analysis_failure={
                            "exception_type": type(upper_failure).__name__,
                            "reason": str(upper_failure),
                            "failure_context": dict(
                                getattr(upper_failure, "failure_context", {}) or {}
                            ),
                        },
                    )
                    upper_failure.failure_context = {
                        **dict(
                            getattr(upper_failure, "failure_context", {}) or {}
                        ),
                        "history_recovery": dict(history_recovery),
                    }
                    raise
                except Exception as upper_failure:
                    history_recovery["reason"] = (
                        "upper_expanded_analysis_failed"
                    )
                    history_recovery["attempts"][1].update(
                        status="analysis_failed",
                        analysis_failure={
                            "exception_type": type(upper_failure).__name__,
                            "reason": str(upper_failure),
                            "failure_context": dict(
                                getattr(upper_failure, "failure_context", {}) or {}
                            ),
                        },
                    )
                    upper_failure.failure_context = {
                        **dict(
                            getattr(upper_failure, "failure_context", {}) or {}
                        ),
                        "history_recovery": dict(history_recovery),
                    }
                    raise
                history_recovery["attempts"][1]["status"] = "analysis_passed"
                expanded_rows = upper_rows
                expanded_closed_rows = upper_closed_rows
                expanded_first_time = upper_first_time
                expanded_last_time = upper_last_time
                expanded_last_dt = upper_last_dt
                adopted_recovery_days = upper_days
            else:
                history_recovery["attempts"][0]["status"] = "analysis_passed"
            history_recovery.update(
                reason=(
                    "upper_expanded_history_passed_original_chain"
                    if history_recovery["attempt_count"] == 2
                    else "expanded_history_passed_original_chain"
                ),
                analysis_chain_passed=True,
                adopted_lookback_days=adopted_recovery_days,
            )
            source_scope = dict(analysis.get("source_scope") or {})
            source_scope.update(
                scope="configured_current_input",
                configured_lookback_days=adopted_recovery_days,
                history_recovery_applied=True,
                instrument_lifetime_claimed=False,
            )
            analysis["source_scope"] = source_scope
            analysis["history_recovery"] = dict(history_recovery)
            rows = expanded_rows
            closed_rows = expanded_closed_rows
            market_data_time = expanded_last_time
            market_dt = expanded_last_dt
            market_data_date = requested_trade_date
        worker_revision = {}
        expectation = config.get("run_revision_expectation")
        if isinstance(expectation, Mapping):
            from .run_revision import validate_worker_analysis_revision
            worker_revision = validate_worker_analysis_revision(
                analysis, expectation, symbol=meta.symbol)
        recommendation_level = str(config.get("recommendation_level", "L0")).upper()
        if recommendation_level == "L0":
            candidates = l0_recommendation_candidates(
                analysis.get("l0_signal_bundle") or {}, symbol=meta.symbol, name=meta.name,
                reference_price=float(closed_rows[-1]["close"]), reference_time=market_data_time)
        else:
            daily_l1 = dict(analysis.get("l1_daily_signal_bundle") or {})
            candidates = [
                {
                    **dict(item),
                    "symbol": meta.symbol,
                    "name": meta.name,
                    "side_label": (
                        "买" if str(item.get("side") or "").lower() == "buy" else "卖"
                    ),
                    "bsp_label": _BSP_LABELS.get(
                        str(item.get("bsp_code") or "").upper(),
                        str(item.get("bsp_code") or "").upper(),
                    ),
                }
                for item in [
                    *(daily_l1.get("formal_signals") or []),
                    *(daily_l1.get("prediction_signals") or []),
                ]
                if isinstance(item, Mapping)
            ]
        event_bundle = analysis["event_bundle"]
        snapshot_evaluated_at = datetime.now(_SHANGHAI).isoformat(timespec="seconds")
        for candidate in candidates:
            candidate["snapshot_evaluated_at"] = snapshot_evaluated_at
        result = {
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
            "recommendation_level": recommendation_level,
            "l0_signal_bundle": dict(analysis.get("l0_signal_bundle") or {}),
            "prediction_signals": (
                l0_prediction_candidates(
                    analysis.get("l0_signal_bundle") or {}, symbol=meta.symbol, name=meta.name,
                    reference_price=float(closed_rows[-1]["close"]), reference_time=market_data_time,
                )
                if recommendation_level == "L0"
                else [
                    dict(item)
                    for item in candidates
                    if item.get("candidate_bucket") == "watch"
                ]
            ),
            "l0_watch_bundle": dict(analysis.get("l0_watch_bundle") or {}),
            "l0_end_state_proposal": dict(analysis.get("l0_end_state_proposal") or {}),
            "l1_daily_signal_diagnostics": dict(
                dict(analysis.get("l1_daily_signal_bundle") or {}).get("diagnostics") or {}
            ),
            "candidates": candidates,
            "coverage": dict(analysis["coverage"]),
            "duration_seconds": round(
                (datetime.now() - started_at).total_seconds(), 3
            ),
        }
        if analysis.get("chart_snapshot") and any(
            item.get("bsp_code") in {"1B", "2B", "3B"}
            for item in [*candidates, *result["prediction_signals"]]
        ):
            result["chart_snapshot"] = analysis["chart_snapshot"]
        if history_recovery is not None:
            if bool(config.get("refresh", True)):
                try:
                    write_cached_klines(
                        Path(str(config.get("cache_root") or "data/a_share/kline_cache")),
                        meta.symbol,
                        rows,
                        base_level=base_level,
                        bar_time_semantics=str(
                            config.get("bar_time_semantics") or "end"
                        ).lower(),
                        market=str(config.get("market") or "cn_sh_sz"),
                    )
                except Exception as cache_error:
                    history_recovery["reason"] = "expanded_cache_commit_failed"
                    cache_error.failure_context = {
                        **dict(getattr(cache_error, "failure_context", {}) or {}),
                        "history_recovery": dict(history_recovery),
                    }
                    raise
            history_recovery.update(
                adopted=True,
                cache_replaced=bool(config.get("refresh", True)),
            )
            analysis["history_recovery"] = dict(history_recovery)
            result["source_scope"] = dict(analysis.get("source_scope") or {})
            result["history_recovery"] = dict(history_recovery)
        return result
    except OfficialAnalysisError as exc:
        if history_recovery is not None:
            exc.failure_context = {
                **dict(getattr(exc, "failure_context", {}) or {}),
                "history_recovery": dict(history_recovery),
            }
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
        if history_recovery is not None:
            exc.failure_context = {
                **dict(getattr(exc, "failure_context", {}) or {}),
                "history_recovery": dict(history_recovery),
            }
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
    if config.get("analysis_enabled") is False:
        raise RuntimeError("A股分析已停用")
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
    analyzed_candidates = [
        dict(candidate)
        for result in results
        if result.get("ok") is True
        for candidate in (result.get("candidates") or [])
        if isinstance(candidate, Mapping)
    ]
    position_ledger = load_position_ledger(config.get("position_ledger_path"))
    all_candidates, position_gate = filter_publishable_candidates(
        analyzed_candidates, position_ledger
    )
    sell_signals = [dict(candidate) for candidate in all_candidates
                    if candidate.get("side") == "sell"
                    and candidate.get("candidate_bucket") == "confirmed"
                    and (candidate.get("signal_confirmed") is True or candidate.get("bsp_code") == "3S")]
    sell_signals.sort(key=lambda item: (str(item.get("confirmation_time") or ""), str(item.get("symbol") or "")), reverse=True)
    for rank, candidate in enumerate(sell_signals, 1): candidate["rank"] = rank
    from .l1_daily_signals import (
        l1_formal_candidate_verified,
        l1_near_candidate_verified,
    )
    formal_signals = [
        dict(candidate)
        for candidate in all_candidates
        if candidate.get("candidate_bucket") == "confirmed"
        and candidate.get("bsp_code") in SUPPORTED_BSP_CODES
        and (
            (
                candidate.get("signal_kind") == "divergence_fractal"
                and candidate.get("signal_confirmed") is True
            )
            or l1_formal_candidate_verified(candidate)
        )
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
    prediction_signals = [
        dict(event)
        for result in results if result.get("ok") is True
        for event in result.get("prediction_signals") or []
        if str(event.get("target_level") or "").upper() != "L1"
        or l1_near_candidate_verified(event)
    ]
    prediction_signals, prediction_position_gate = filter_publishable_candidates(
        prediction_signals, position_ledger
    )
    position_gate["analyzed_prediction_sell_count"] = prediction_position_gate[
        "analyzed_sell_count"
    ]
    position_gate["held_prediction_sell_count"] = prediction_position_gate[
        "held_sell_count"
    ]
    prediction_signals.sort(key=lambda item: (str(item.get("bsp_code") or ""),
        str(item.get("event_time") or ""), str(item.get("symbol") or "")), reverse=True)
    for rank, event in enumerate(prediction_signals, 1):
        event["rank"] = rank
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
    publication_policy = str(
        config.get("publication_policy") or "coverage_thresholds"
    ).strip().lower()
    if publication_policy not in {"coverage_thresholds", "successful_stocks"}:
        raise ValueError(
            "publication_policy must be coverage_thresholds or successful_stocks"
        )
    partial_result_publication = publication_policy == "successful_stocks"
    if partial_result_publication:
        minimum_success_ratio = None
        max_failure_count = None
    else:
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
    result_symbols = [str(item.get("symbol") or item.get("code") or "") for item in results]
    exact_once_results_passed = bool(
        symbols
        and len(symbols) == len(result_symbols)
        and len(set(symbols)) == len(symbols)
        and sorted(result_symbols) == sorted(symbols)
    )
    strict_gate = bool(config.get("strict_production_gate")) or expected_stock_count is not None
    deterministic_ratio = failure_classes["deterministic"] / len(results) if results else 1.0
    transient_ratio = failure_classes["transient"] / len(results) if results else 1.0
    failure_ratio_gate_applied = strict_gate and not partial_result_publication
    deterministic_limit = float(config.get("max_deterministic_failure_ratio", 0.03)) if failure_ratio_gate_applied else None
    transient_limit = float(config.get("max_transient_failure_ratio", 0.005)) if failure_ratio_gate_applied else None
    ratio_passed = (
        not failure_ratio_gate_applied
        or (deterministic_ratio <= float(deterministic_limit) and transient_ratio <= float(transient_limit) and failure_classes["unknown"] == 0)
    )
    if partial_result_publication:
        coverage_passed = bool(
            success_count > 0
            and expected_stock_count is not None
            and expected_count_passed
            and exact_once_results_passed
        )
    else:
        coverage_passed = bool(
            results
            and success_ratio >= float(minimum_success_ratio)
            and (
                max_failure_count is None
                or failure_count <= max_failure_count
            )
            and expected_count_passed
            and ratio_passed
        )
    coverage_reason = (
        "coverage_ok"
        if coverage_passed
        else "no_successful_stocks"
        if partial_result_publication and success_count == 0
        else "expected_stock_count_mismatch"
        if partial_result_publication and (
            expected_stock_count is None or not expected_count_passed
        )
        else "result_identity_mismatch"
        if partial_result_publication and not exact_once_results_passed
        else "deterministic_failures"
        if failure_classes["deterministic"]
        else "transient_failures"
        if failure_classes["transient"]
        else "unknown_failures"
        if failure_classes["unknown"]
        else "coverage_mismatch"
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
    l1_rejections: dict[str, int] = {}
    l1_daily_totals = {
        "original_buy_event_count": 0,
        "original_sell_event_count": 0,
        "formal_count": 0,
        "near_count": 0,
        "rejected_event_count": 0,
    }
    for result in results:
        diagnostics = dict(result.get("l1_daily_signal_diagnostics") or {})
        for key in l1_daily_totals:
            l1_daily_totals[key] += _as_int(diagnostics.get(key))
        for reason, count in dict(diagnostics.get("rejection_reason_counts") or {}).items():
            l1_rejections[str(reason)] = l1_rejections.get(str(reason), 0) + _as_int(count)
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
            "publication_policy": publication_policy,
            "partial_results": failure_count > 0,
            "failure_ratio_gate_applied": failure_ratio_gate_applied,
            "min_success_ratio": minimum_success_ratio,
            "max_failure_count": max_failure_count,
            "expected_stock_count": expected_stock_count,
            "actual_stock_count": len(stocks),
            "unique_stock_count": unique_stock_count,
            "expected_count_passed": expected_count_passed,
            "exact_once_results_passed": exact_once_results_passed,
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
            "classification": "pass" if coverage_passed else coverage_reason,
            "reason": coverage_reason,
        },
        "candidate_count": len(all_candidates),
        "analyzed_candidate_count": len(analyzed_candidates),
        "position_gate": position_gate,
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
        "l1_daily_signal_diagnostics": {
            **l1_daily_totals,
            "rejection_reason_counts": l1_rejections,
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
        "prediction_signals": prediction_signals,
        "prediction_counts": {code: sum(event.get("bsp_code") == code for event in prediction_signals)
                              for code in SUPPORTED_BSP_CODES},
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
