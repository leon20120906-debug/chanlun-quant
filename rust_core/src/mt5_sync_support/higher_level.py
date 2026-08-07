from __future__ import annotations

import json
import sys
import calendar
import hashlib
import os
import shutil
import tempfile
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

HIGHER_LEVEL_ENGINES = ("legacy", "shadow", "sidepath")
AUTHORITATIVE_ENGINE_BY_MODE = {
    "legacy": "legacy",
    "shadow": "legacy",
    "sidepath": "sidepath_same_level",
}
SUPPORTED_LEVELS = ("L0", "L1", "L2", "L3", "L4")
SHADOW_OUTPUT_DIRNAME = "sidepath_shadow"
SIDEPATH_AUDIT_DIRNAME = "sidepath_audit"
SIDEPATH_TIMING_KEYS = (
    "authoritative_outcome",
    "market_revision",
    "contract_validation",
    "audit_stage",
    "macd_resolve",
    "bsp_event_build",
    "online_observers",
    "official_publish",
    "receipt",
)


def _new_sidepath_stage_timing() -> dict[str, float]:
    """Return numeric-only timing fields for one side-path invocation."""
    return {key: 0.0 for key in SIDEPATH_TIMING_KEYS}


def _record_sidepath_stage(
    timing: Mapping[str, float] | dict[str, float] | None,
    key: str,
    started: float,
) -> None:
    if isinstance(timing, dict):
        timing[key] = round(max(0.0, time.perf_counter() - started), 6)


def _canonical_revision(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def canonical_market_input_revision(
    rows: Sequence[Mapping[str, Any]] | None,
    *,
    base_level: str,
    rows_are_proven_closed: bool = False,
    proven_closed_revision: str = "",
) -> str:
    """Hash only the proven closed-Kline prefix used by observers/signals.

    The final source row is intentionally excluded without an explicit UTC
    proof.  This keeps an in-progress bar from changing a stable cache key or
    leaking future data into a supposedly closed-bar decision.
    """
    source = [row for row in (rows or []) if isinstance(row, Mapping)]
    try:
        closed = (
            list(source)
            if rows_are_proven_closed
            else select_proven_closed_rows(source, base_level=base_level)
        )
    except (TypeError, ValueError):
        # A malformed feed must fail closed.  The empty revision is distinct
        # from a valid empty prefix and therefore cannot produce a cache hit.
        return "sha256:invalid-closed-kline-input"
    closed_revision = str(proven_closed_revision or "")
    if rows_are_proven_closed and closed_revision:
        digest = closed_revision
    else:
        digest = chunk_merkle_revision(closed)
    return _canonical_revision(
        {
            "schema_version": "market_input_revision_v2",
            "base_level": str(base_level).strip().upper(),
            "row_count": len(closed),
            "chunk_size": 1024,
            "closed_chunk_merkle_revision": digest,
        }
    )


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        # ver8: delivery/ + rust_core/
        if (candidate / "rust_core").is_dir() and (candidate / "delivery").is_dir():
            if (candidate / "delivery" / "src").is_dir():
                return candidate
        # legacy ver7 markers
        if (candidate / "rust_core").is_dir() and (candidate / "ver5_delivery_layer").is_dir():
            return candidate
    raise RuntimeError(
        f"unable to locate repo root containing rust_core and delivery from {current}"
    )


def _resolve_ver5_src(repo_root: Path) -> Path:
    # ver8 flat delivery package
    delivery_src = repo_root / "delivery" / "src"
    if delivery_src.is_dir():
        return delivery_src
    # legacy nested release under ver5_delivery_layer
    delivery_root = repo_root / "ver5_delivery_layer"
    release_roots = sorted(
        path for path in delivery_root.glob("chan.py_ver5_release_*") if path.is_dir()
    )
    for release_root in release_roots:
        src = release_root / "src"
        if src.is_dir():
            return src
    raise RuntimeError(f"unable to locate delivery src under {repo_root}")


REPO_ROOT = _find_repo_root()
VER5_SRC = _resolve_ver5_src(REPO_ROOT)


def _prioritize_local_ver5_imports() -> None:
    """Keep the repository delivery package ahead of any installed namesake."""
    source = str(VER5_SRC)
    while source in sys.path:
        sys.path.remove(source)
    sys.path.insert(0, source)
    package_paths = {
        "chan_recursive_engine": VER5_SRC / "chan_recursive_engine",
        "chan_recursive_engine.pipeline": VER5_SRC / "chan_recursive_engine" / "pipeline",
    }
    for package_name, local_path in package_paths.items():
        package = sys.modules.get(package_name)
        search_path = getattr(package, "__path__", None)
        if search_path is None:
            continue
        local = str(local_path)
        while local in search_path:
            search_path.remove(local)
        search_path.insert(0, local)


_prioritize_local_ver5_imports()

from chan_bsp.macd_input import (  # noqa: E402
    KlinePrefixView,
    _make_verified_closed_prefix_view,
    make_macd_cache_key,
)

from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    build_l0_to_l4_delivery,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (  # noqa: E402
    ValidatedSidepathContractProof,
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    build_authoritative_l0_to_l4_outcome,
    audit_lifecycle_metadata,
    sidepath_algorithm_revision,
)
from chan_recursive_engine.pipeline.same_level_recursive import (  # noqa: E402
    bind_market_input_revision,
    canonical_input_revision,
)
from mt5_sync_support.closed_bars import select_proven_closed_rows  # noqa: E402
from mt5_sync_support.kline_cache_store import chunk_merkle_revision  # noqa: E402
from chan_recursive_engine.pipeline.same_level_sidepath_job import (  # noqa: E402
    _load_current_sidepath_bundle,
    run_l0_to_l4_sidepath_job,
)

from chan_recursive_engine.pipeline.official_same_level_delivery import (  # noqa: E402
    OFFICIAL_ENGINE as SIDEPATH_OFFICIAL_ENGINE,
    _finalize_publication_journal,
    prepare_official_same_level_bundle,
    publish_official_same_level_bundle as _publish_official_same_level_bundle,
    _rollback_publication_journal,
)


def publish_official_same_level_bundle(
    bundle: Mapping[str, Any],
    *,
    output_dir: Path,
    stub: str,
    mt5_dir: Path,
    write_full: bool = True,
    defer_cleanup: bool = False,
    signal_payloads: Mapping[str, Any] | None = None,
    contract_proof: ValidatedSidepathContractProof | None = None,
) -> Mapping[str, Any]:
    return _publish_official_same_level_bundle(
        bundle,
        output_dir=output_dir,
        stub=stub,
        mt5_dir=mt5_dir,
        write_full=bool(write_full),
        defer_cleanup=bool(defer_cleanup),
        signal_payloads=signal_payloads,
        contract_proof=contract_proof,
    )


def resolve_higher_level_engine(value: object) -> str:
    engine = str(value or "").strip().lower()
    if engine not in HIGHER_LEVEL_ENGINES:
        allowed = "|".join(HIGHER_LEVEL_ENGINES)
        raise ValueError(f"higher_level_engine must be one of {allowed}, got: {value!r}")
    return engine


_SIGNAL_VIEW_KEYS = (
    "schema_version",
    "symbol",
    "base_level",
    "status",
    "levels",
    "centers_by_level",
    "manifest",
    "mt5_generation",
)


def _compact_signal_bundle(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Project only structure needed by BSP/MACD/online signal consumers.

    The full authoritative bundle can carry a large analysis report and
    provenance/audit graphs.  Signal decisions use levels, centers, manifest,
    generation, and the L0 movement analysis needed by the prospective-tail
    gate.  Nested values are intentionally shared (read-only by contract), so
    this projection allocates no per-segment copies and retains the complete
    historical MACD prefix separately.
    """
    view = {
        key: bundle[key]
        for key in _SIGNAL_VIEW_KEYS
        if key in bundle
    }
    report = bundle.get("analysis_report")
    if isinstance(report, Mapping):
        l0_rows = [
            row
            for row in (report.get("levels") or [])
            if isinstance(row, Mapping)
            and str(row.get("level") or "").upper() == "L0"
        ]
        if l0_rows:
            view["analysis_report"] = {"levels": l0_rows}
    return view


def build_sidepath_signal_payloads(
    bundle: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]] | None = None,
    first_class_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    expire_minutes: int = 30,
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
    _closed_prefix_proven: bool = False,
    kline_generation_revision: str = "",
    kline_time_index: Sequence[datetime] | None = None,
    kline_order_revision: str = "",
    kline_tail_time: datetime | None = None,
    _macd_force_full: bool = False,
    _contract_proof: ValidatedSidepathContractProof | None = None,
    _stage_timing: dict[str, float] | None = None,
    _contract_validation_counter: list[int] | None = None,
) -> dict[str, Any]:
    """Build new official BSP events for local audit only."""
    source_klines = klines or ()
    if all(isinstance(row, Mapping) for row in source_klines):
        # Only the internal sidepath adapter may claim the complete closed
        # prefix proof.  Public/direct callers retain the old strict path.
        generation_revision = str(
            kline_generation_revision
            or dict(bundle.get("mt5_generation") or {}).get("revision")
            or ""
        )
        if _closed_prefix_proven and generation_revision:
            kline_rows = _make_verified_closed_prefix_view(
                source_klines,
                generation_revision=generation_revision,
                time_index=kline_time_index,
                order_revision=kline_order_revision,
                tail_time=kline_tail_time,
            )
        else:
            kline_rows = KlinePrefixView(source_klines)
    else:
        kline_rows = [dict(row) for row in source_klines if isinstance(row, Mapping)]
    failures: dict[str, str] = {}
    contract_validation: dict[str, Any] = {
        "passed": False,
        "errors": ["official sidepath contract validation did not run"],
    }
    shared_macd_rows: Sequence[Mapping[str, Any]] | None = None
    if kline_rows:
        macd_started = time.perf_counter()
        try:
            from chan_bsp.macd_input import resolve_prefix_macd_rows

            shared_macd_rows = resolve_prefix_macd_rows(
                kline_rows,
                macd_rows,
                cache_key=make_macd_cache_key(
                    symbol,
                    base_level,
                    algorithm_revision=sidepath_algorithm_revision(),
                ),
                force_full=bool(_macd_force_full),
            )
        except Exception as exc:
            failures["macd_context"] = f"{type(exc).__name__}: {exc}"
            shared_macd_rows = []
        finally:
            _record_sidepath_stage(_stage_timing, "macd_resolve", macd_started)
    try:
        from chan_bsp.bundle import build_official_bsp_event_bundle
        if _contract_proof is None:
            if _contract_validation_counter is not None:
                _contract_validation_counter[0] += 1
            contract_validation = validate_l0_to_l4_sidepath_bundle(bundle)
        else:
            try:
                contract_validation = _contract_proof.validation_for(bundle)
            except RuntimeError:
                # Re-run the strict validator for diagnostics, but reject the
                # stale proof rather than returning events for an unbound
                # object/revision.  This is fail-closed for in-place mutation
                # and shallow/deep copies alike.
                if _contract_validation_counter is not None:
                    _contract_validation_counter[0] += 1
                validate_l0_to_l4_sidepath_bundle(bundle)
                raise
        # Preserve the historical identity seam when no market prefix is
        # supplied (there is no heavyweight signal analysis to compact).
        signal_bundle = _compact_signal_bundle(bundle) if kline_rows else bundle
        bsp_started = time.perf_counter()
        try:
            bsp_events = build_official_bsp_event_bundle(
                bundle=signal_bundle,
                symbol=symbol,
                base_level=base_level,
                klines=kline_rows,
                expire_minutes=max(1, int(expire_minutes or 30)),
                contract_validation=contract_validation,
                first_class_anchor_ledger=list(first_class_anchor_ledger or []),
                macd_rows=shared_macd_rows,
                bundle_revision=str(contract_validation.get("bundle_revision") or ""),
            )
        finally:
            _record_sidepath_stage(_stage_timing, "bsp_event_build", bsp_started)
    except Exception as exc:  # structure publishing remains available
        if _stage_timing is not None and "bsp_event_build" not in _stage_timing:
            _stage_timing["bsp_event_build"] = 0.0
        failures["bsp_events"] = str(exc)
        bsp_events = {
            "schema_version": "chan_bsp_events_v1",
            "status": "unavailable",
            "reason": f"official_bsp_events_failed: {exc}",
            "events": [],
            "triggered_events": [],
        }
    if str(bsp_events.get("status") or "") != "ok":
        failures.setdefault("bsp_events", str(bsp_events.get("reason") or "official_bsp_events_unavailable"))
    return {
        "bsp_events": bsp_events,
        "signal_status": "ok" if not failures else "warning",
        "signal_failures": failures,
    }


def _observe_official_bsp_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Persist one causal closed-bar observation; never publish to MT5."""
    from chan_bsp.events import BSP_RULES_REVISION
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator
    from mt5_sync_support.closed_bars import kline_close_time, parse_kline_open_time

    observer = OnlineBspOrchestrator(
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
    )
    previous = observer.snapshot()
    if not klines:
        result = observer.invalidate_nonadvancing_observation(
            reason="no_proven_closed_kline",
            details={
                "event_bundle_snapshot_revision": str(
                    event_bundle.get("snapshot_revision") or ""
                )
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "no_proven_closed_kline"
        return result
    last_raw = klines[-1]
    if not isinstance(last_raw, Mapping):
        result = observer.invalidate_nonadvancing_observation(
            reason="invalid_latest_proven_closed_kline",
            details={
                "event_bundle_snapshot_revision": str(
                    event_bundle.get("snapshot_revision") or ""
                )
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "invalid_latest_proven_closed_kline"
        return result
    last_row = last_raw
    opened = parse_kline_open_time(
        last_row.get("time") or last_row.get("datetime") or last_row.get("timestamp")
    )
    closed = kline_close_time(last_row, base_level=base_level)
    bar_seq = int(calendar.timegm(opened.utctimetuple()))
    previous_clock = dict(previous.get("last_clock") or {})
    if previous_clock and bar_seq <= int(previous_clock.get("as_of_bar_seq") or -1):
        current_revision = str(event_bundle.get("snapshot_revision") or "")
        previous_revision = str(
            previous_clock.get("snapshot_revision") or ""
        )
        current_market = event_bundle.get("market_structure_snapshot")
        previous_market = previous.get("market_structure_snapshot")
        same_market_identity = bool(
            isinstance(current_market, Mapping)
            and isinstance(previous_market, Mapping)
            and str(current_market.get("snapshot_revision") or "")
            and str(current_market.get("snapshot_revision") or "")
            == str(previous_market.get("snapshot_revision") or "")
            and str(
                dict(current_market.get("as_of") or {}).get(
                    "source_structure_snapshot_revision"
                )
                or ""
            )
            == current_revision
            and str(
                dict(previous_market.get("as_of") or {}).get(
                    "source_structure_snapshot_revision"
                )
                or ""
            )
            == previous_revision
        )
        exact_duplicate = bool(
            current_revision
            and current_revision == previous_revision
            and (
                same_market_identity
                or (
                    current_market is None
                    and not previous_market
                )
            )
        )
        if exact_duplicate:
            result = deepcopy(previous)
            result["observation_status"] = "no_new_closed_bar"
            result["observation_reason"] = (
                "latest_proven_closed_bar_already_observed"
            )
            result["current_decision"] = {"emitted": False, "signal": None}
            return result
        result = observer.invalidate_nonadvancing_observation(
            reason="nonadvancing_official_snapshot_changed",
            details={
                "incoming_bar_seq": bar_seq,
                "last_bar_seq": int(
                    previous_clock.get("as_of_bar_seq") or -1
                ),
                "incoming_snapshot_revision": current_revision,
                "last_snapshot_revision": previous_revision,
                "market_snapshot_identity_equal": same_market_identity,
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = (
            "nonadvancing_official_snapshot_changed"
        )
        return result
    clock = {
        "as_of_bar_seq": bar_seq,
        "as_of_bar_close_time": closed.strftime("%Y-%m-%d %H:%M:%S"),
        "generation_seq": int(previous_clock.get("generation_seq") or 0) + 1,
        "snapshot_revision": str(
            event_bundle.get("snapshot_revision")
            or _canonical_revision(
                {
                    "blocked_official_bsp_event_bundle": dict(event_bundle),
                    "as_of_bar_seq": bar_seq,
                }
            )
        ),
        "rules_revision": BSP_RULES_REVISION,
    }
    if str(event_bundle.get("status") or "") != "ok":
        blocked_reason = str(
            event_bundle.get("reason") or "official_bsp_event_bundle_not_ok"
        )
        result = observer.record_blocked_observation(
            clock=clock,
            reason=blocked_reason,
            details={
                "status": str(event_bundle.get("status") or ""),
                "reason": str(event_bundle.get("reason") or ""),
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "official_bsp_event_bundle_not_ok"
        return result
    previous_rules_revision = str(previous_clock.get("rules_revision") or "")
    rules_revision_changed = bool(
        previous_rules_revision
        and previous_rules_revision != BSP_RULES_REVISION
    )
    blocked_gap_recovery = bool(previous.get("pending_blocked_gap_recovery"))
    try:
        result = observer.observe(
            event_bundle=event_bundle,
            clock=clock,
            warmup=not bool(previous_clock) or rules_revision_changed,
        )
    except ValueError as exc:
        result = observer.record_blocked_observation(
            clock=clock,
            reason="official_bsp_observation_contract_failed",
            details={"error": str(exc)},
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = (
            f"official_bsp_observation_contract_failed: {exc}"
        )
        return result
    if not previous_clock:
        result["observation_status"] = "warmup"
        result["observation_reason"] = "initial_snapshot_never_publishes_old_events"
    elif rules_revision_changed:
        result["observation_status"] = "rule_upgrade_warmup"
        result["observation_reason"] = (
            "rules_revision_changed_old_setups_cancelled_new_snapshot_never_publishes"
        )
    elif blocked_gap_recovery:
        result["observation_status"] = "blocked_gap_recovery_warmup"
        result["observation_reason"] = (
            "previous_closed_prefix_was_blocked_recovery_never_publishes_old_events"
        )
    else:
        result["observation_status"] = "observed"
        result["observation_reason"] = "new_proven_closed_bar_observed"
    return result


def _observe_macd_early_warning_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    formal_online_state: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
    warning_lane: str = "watch",
) -> dict[str, Any]:
    """Persist the advisory MACD warning lane with the same closed-bar clock.

    The observer owns an independent state file and cannot write the formal
    BSP outbox or realtime first-class anchor ledger.
    """

    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
        MACD_PREWATCH_WARNING_RULES_REVISION,
    )
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
        MacdPrewatchWarningObserver,
    )

    normalized_lane = str(warning_lane).strip().lower()
    if normalized_lane == "watch":
        observer_type = MacdEarlyWarningObserver
        warning_rules_revision = MACD_EARLY_WARNING_RULES_REVISION
        warning_diagnostics_key = "macd_early_warning_diagnostics"
        observed_reason = "macd_early_warning_prefix_observed"
    elif normalized_lane == "prewatch":
        observer_type = MacdPrewatchWarningObserver
        warning_rules_revision = MACD_PREWATCH_WARNING_RULES_REVISION
        warning_diagnostics_key = "macd_prewatch_warning_diagnostics"
        observed_reason = "macd_prewatch_warning_prefix_observed"
    else:
        raise ValueError(f"unsupported MACD warning lane: {warning_lane}")

    observer = observer_type(
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
    )
    previous = observer.snapshot()
    formal_clock = dict(formal_online_state.get("last_clock") or {})
    reconstructed_blocked_clock = False
    if not formal_clock:
        if not klines:
            result = deepcopy(previous)
            result["observation_status"] = "blocked"
            result["observation_reason"] = (
                "formal_closed_bar_clock_unavailable_state_preserved"
            )
            result["current_advisory"] = {
                **dict(result.get("current_advisory") or {}),
                "alerted": False,
                "alert": None,
            }
            return result
        from mt5_sync_support.closed_bars import (
            kline_close_time,
            parse_kline_open_time,
        )

        last_raw = klines[-1]
        if not isinstance(last_raw, Mapping):
            result = deepcopy(previous)
            result["observation_status"] = "blocked"
            result["observation_reason"] = (
                "invalid_latest_proven_closed_kline"
            )
            result["current_advisory"] = {
                **dict(result.get("current_advisory") or {}),
                "alerted": False,
                "alert": None,
            }
            return result
        last_row = last_raw
        opened = parse_kline_open_time(
            last_row.get("time")
            or last_row.get("datetime")
            or last_row.get("timestamp")
        )
        closed = kline_close_time(last_row, base_level=base_level)
        previous_warning_clock = dict(previous.get("last_clock") or {})
        formal_clock = {
            "as_of_bar_seq": int(
                calendar.timegm(opened.utctimetuple())
            ),
            "as_of_bar_close_time": closed.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "generation_seq": int(
                previous_warning_clock.get("generation_seq") or 0
            )
            + 1,
            "snapshot_revision": str(
                event_bundle.get("snapshot_revision")
                or _canonical_revision(
                    {
                        "blocked_warning_event_bundle": dict(
                            event_bundle
                        ),
                        "closed_bar_time": closed.strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                    }
                )
            ),
            "rules_revision": (
                warning_rules_revision
            ),
        }
        reconstructed_blocked_clock = True
    warning_clock = {
        **formal_clock,
        "rules_revision": warning_rules_revision,
    }
    previous_clock = dict(previous.get("last_clock") or {})
    if previous_clock and int(warning_clock["as_of_bar_seq"]) <= int(
        previous_clock.get("as_of_bar_seq") or -1
    ):
        result = deepcopy(previous)
        result["observation_status"] = "no_new_closed_bar"
        result["observation_reason"] = (
            "latest_proven_closed_bar_already_observed"
        )
        result["current_advisory"] = {
            **dict(result.get("current_advisory") or {}),
            "alerted": False,
            "alert": None,
        }
        return result
    formal_status = str(
        formal_online_state.get("observation_status") or ""
    )
    warning_diagnostics = dict(
        event_bundle.get(warning_diagnostics_key) or {}
    )
    prospective_diagnostics = dict(
        event_bundle.get("prospective_tail_diagnostics") or {}
    )
    upstream_warning_unavailable = bool(
        str(warning_diagnostics.get("status") or "") != "ok"
        or str(prospective_diagnostics.get("status") or "") != "ok"
    )
    if (
        str(event_bundle.get("status") or "") != "ok"
        or formal_status == "blocked"
        or upstream_warning_unavailable
        or reconstructed_blocked_clock
    ):
        blocked_reason = (
            str(event_bundle.get("reason") or "")
            or str(warning_diagnostics.get("reason") or "")
            or str(prospective_diagnostics.get("reason") or "")
            or str(formal_online_state.get("observation_reason") or "")
            or (
                "formal_closed_bar_clock_reconstructed_as_blocked_gap"
                if reconstructed_blocked_clock
                else "formal_or_warning_observation_blocked"
            )
        )
        result = observer.record_blocked_observation(
            clock=warning_clock,
            reason=blocked_reason,
            details={
                "formal_observation_status": formal_status,
                "formal_observation_reason": str(
                    formal_online_state.get("observation_reason") or ""
                ),
                "macd_early_warning_diagnostics": warning_diagnostics,
                "warning_lane": normalized_lane,
                "prospective_tail_diagnostics": prospective_diagnostics,
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = blocked_reason
        return result
    warmup = bool(
        not previous_clock
        or previous.get("pending_blocked_gap_recovery") is True
        or formal_status
        in {
            "warmup",
            "rule_upgrade_warmup",
            "blocked_gap_recovery_warmup",
        }
    )
    result = observer.observe(
        event_bundle=event_bundle,
        clock=warning_clock,
        warmup=warmup,
    )
    if previous.get("pending_blocked_gap_recovery") is True:
        result["observation_status"] = "blocked_gap_recovery_warmup"
        result["observation_reason"] = (
            "warning_gap_recovery_never_alerts_existing_prediction"
        )
    else:
        result["observation_status"] = "warmup" if warmup else "observed"
        result["observation_reason"] = (
            "initial_or_formal_recovery_warning_warmup"
            if warmup
            else observed_reason
        )
    return result


def _observe_macd_prewatch_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    formal_online_state: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return _observe_macd_early_warning_prefix(
        event_bundle=event_bundle,
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
        formal_online_state=formal_online_state,
        klines=klines,
        warning_lane="prewatch",
    )


def _authoritative_engine(mode: str) -> str:
    return AUTHORITATIVE_ENGINE_BY_MODE[resolve_higher_level_engine(mode)]


def _empty_counts() -> dict[str, int]:
    return {level: 0 for level in SUPPORTED_LEVELS}


def _counts_from_bundle(bundle: Mapping[str, Any] | None) -> dict[str, int]:
    counts = _empty_counts()
    if not isinstance(bundle, Mapping):
        return counts
    levels = bundle.get("levels") or {}
    if not isinstance(levels, Mapping):
        return counts
    for level in SUPPORTED_LEVELS:
        payload = levels.get(level) or {}
        if not isinstance(payload, Mapping):
            continue
        segments = payload.get("segments")
        if isinstance(segments, list):
            counts[level] = len(segments)
        else:
            counts[level] = int(payload.get("segment_count") or 0)
    return counts


def _counts_from_manifest(manifest: Mapping[str, Any] | None, *, l0_count: int = 0) -> dict[str, int]:
    counts = _empty_counts()
    if not isinstance(manifest, Mapping):
        counts["L0"] = int(l0_count or 0)
        return counts
    counts["L0"] = int(manifest.get("input_segment_count") or l0_count or 0)
    for run in manifest.get("level_runs") or []:
        if not isinstance(run, Mapping):
            continue
        next_level = str(run.get("next_level") or "").upper()
        if next_level in counts:
            counts[next_level] = int(run.get("output_segment_count") or 0)
    return counts


def _load_bundle(output_dir: Path, stub: str) -> dict[str, Any] | None:
    # Incremental publications intentionally retain ``*_full`` artifacts as a
    # baseline.  They are not the current generation and must never be loaded
    # for a cache repair or market-observer refresh.  Reconstruct the current
    # bundle from the manifest-bound per-level sidepath outputs first; this is
    # also the source used by the authoritative sidepath job's cache hit.
    current_sidepath_dir = Path(output_dir) / SIDEPATH_AUDIT_DIRNAME
    if current_sidepath_dir.is_dir():
        try:
            return _load_current_sidepath_bundle(current_sidepath_dir, stub)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            # A full generation may be in the middle of a staged publication;
            # retain the historical candidates as a narrow compatibility
            # fallback only when no complete current sidepath set exists.
            pass
    # The audit writer uses the historical ``sidepath_full`` suffix while the
    # official local publisher uses the shorter ``L0_to_L4_full`` name.  Both
    # are retained-baseline compatibility artifacts, not current truth.
    candidates = (
        output_dir / f"{stub}_L0_to_L4_full.json",
        output_dir / f"{stub}_L0_to_L4_sidepath_full.json",
    )
    for path in candidates:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _load_sidepath_state(output_dir: Path, stub: str) -> dict[str, Any] | None:
    path = output_dir / f"{stub}_L0_to_L4_sidepath_state.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _authoritative_same_level_outcome(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    previous_state: Mapping[str, Any] | None,
    force_full: bool,
) -> dict[str, Any]:
    """Production bridge to the shared ver5 authoritative recursive entry."""
    return build_authoritative_l0_to_l4_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
        # Preserve higher_level's established monkeypatch/embedding seam.
        builder=build_l0_to_l4_delivery,
    )


def _normalize_published_paths(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return {str(key): str(path) for key, path in value.items()}
    if isinstance(value, (str, Path)):
        path = Path(value)
        return {path.name: str(path)}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        published: dict[str, str] = {}
        for item in value:
            path = Path(str(item))
            published[path.name] = str(path)
        return published
    raise TypeError(f"unsupported published_paths payload: {type(value).__name__}")


def _quality_gate(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(manifest, Mapping):
        return {}
    gate = manifest.get("quality_gate") or {}
    return dict(gate) if isinstance(gate, Mapping) else {}


def _select_market_structure_snapshot_for_export(
    *,
    online_state: Mapping[str, Any],
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
) -> dict[str, Any]:
    """Export only a snapshot bound to the current official event bundle."""
    from chan_bsp.market_structure_snapshot import (
        build_blocked_structure_snapshot,
    )

    bundle_revision = str(event_bundle.get("snapshot_revision") or "")
    online_raw = online_state.get("market_structure_snapshot")
    if (
        not bundle_revision
        and isinstance(online_raw, Mapping)
        and str(online_raw.get("status") or "") == "blocked"
    ):
        # A malformed legacy/mock bundle has no revision to bind against.
        # Preserve only the observer's already-blocked result; never an
        # apparently current analytical snapshot.
        return deepcopy(dict(online_raw))
    bundle_raw = event_bundle.get("market_structure_snapshot")

    def bound(raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, Mapping):
            return None
        candidate = dict(raw)
        as_of = candidate.get("as_of")
        if (
            not isinstance(as_of, Mapping)
            or not bundle_revision
            or str(
                as_of.get("source_structure_snapshot_revision") or ""
            )
            != bundle_revision
        ):
            return None
        return candidate

    online_candidate = bound(online_raw)
    bundle_candidate = bound(bundle_raw)
    online_is_blocked = bool(
        str(online_state.get("observation_status") or "") == "blocked"
        or (
            isinstance(online_raw, Mapping)
            and str(online_raw.get("status") or "") == "blocked"
        )
    )
    if not online_is_blocked and bundle_candidate is not None:
        if online_candidate is not None:
            online_as_of = dict(online_candidate.get("as_of") or {})
            bundle_as_of = dict(bundle_candidate.get("as_of") or {})
            if (
                str(online_candidate.get("snapshot_revision") or "")
                and str(online_candidate.get("snapshot_revision") or "")
                == str(bundle_candidate.get("snapshot_revision") or "")
                and str(online_as_of.get("bar_close_time") or "")
                == str(bundle_as_of.get("bar_close_time") or "")
            ):
                return deepcopy(online_candidate)
        # The current bundle is authoritative when its market snapshot has
        # advanced on price/time without changing levels+centers.
        return deepcopy(bundle_candidate)
    if not online_is_blocked and online_candidate is not None:
        return deepcopy(online_candidate)
    clock = deepcopy(dict(online_state.get("last_clock") or {}))
    clock["snapshot_revision"] = bundle_revision
    return build_blocked_structure_snapshot(
        symbol=symbol,
        base_level=base_level,
        clock=clock,
        reason="market_structure_snapshot_current_bundle_binding_missing",
        details={
            "observation_status": str(
                online_state.get("observation_status") or ""
            ),
            "observation_reason": str(
                online_state.get("observation_reason") or ""
            ),
            "event_bundle_snapshot_revision": bundle_revision,
        },
    )


def _stage_state_path(current_path: Path, stage_dir: Path) -> Path:
    """Copy the prior observer state into a private deferred-commit path."""
    staged = stage_dir / current_path.name
    staged.parent.mkdir(parents=True, exist_ok=True)
    if current_path.is_file():
        shutil.copyfile(current_path, staged)
    return staged


def _begin_commit_journal(root: Path, *, stub: str) -> dict[str, Any]:
    """Create a same-volume rename journal for staged state/audit files."""
    rollback_dir = Path(root) / f".{stub}.production_rollback.{os.getpid()}"
    if rollback_dir.exists():
        shutil.rmtree(rollback_dir, ignore_errors=True)
    rollback_dir.mkdir(parents=True, exist_ok=True)
    return {
        "rollback_dir": rollback_dir,
        "entries": [],
        "rename_count": 0,
        "rollback_bytes_on_disk": 0,
        "rollback_method_counts": {"rename": 0},
    }


def _rollback_commit_journal(journal: Mapping[str, Any] | None) -> None:
    if not isinstance(journal, Mapping):
        return
    entries = list(journal.get("entries") or [])
    for entry in reversed(entries):
        destination = Path(str(entry.get("destination") or ""))
        backup = Path(str(entry.get("backup") or ""))
        existed = bool(entry.get("existed"))
        try:
            if existed and backup.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(backup, destination)
            elif not existed and destination.exists():
                destination.unlink()
        except OSError:
            # Keep rolling back the remaining journal entries; the caller will
            # surface the original publication failure and the next cache proof
            # remains conservative if an external file lock blocks a restore.
            pass
    rollback_dir = Path(str(journal.get("rollback_dir") or ""))
    if str(rollback_dir) not in {"", "."}:
        shutil.rmtree(rollback_dir, ignore_errors=True)
    if isinstance(journal, dict):
        journal["entries"] = []


def _finalize_commit_journal(journal: Mapping[str, Any] | None) -> None:
    if not isinstance(journal, Mapping):
        return
    rollback_dir = Path(str(journal.get("rollback_dir") or ""))
    if str(rollback_dir) not in {"", "."}:
        shutil.rmtree(rollback_dir, ignore_errors=True)


def _commit_staged_files(
    journal: dict[str, Any],
    staged_pairs: Sequence[tuple[Path, Path]],
) -> None:
    """Rename staged files into place, retaining old names for rollback only."""
    rollback_dir = Path(journal["rollback_dir"])
    entries = journal.setdefault("entries", [])
    try:
        for index, (source_raw, destination_raw) in enumerate(staged_pairs):
            source = Path(source_raw)
            destination = Path(destination_raw)
            if not source.is_file():
                continue
            if source.resolve() == destination.resolve():
                # Compatibility publishers may write directly into the
                # destination audit directory instead of a private stage.
                # It is already committed; never rename it away from
                # itself during the outer journal pass.
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            backup = rollback_dir / f"{index:04d}_{destination.name}"
            existed = destination.exists()
            if existed:
                # Both paths are under the same symbol volume.  This is a
                # metadata-only rename, never a hardlink/copy of old bytes.
                os.replace(destination, backup)
            try:
                os.replace(source, destination)
            except Exception:
                if existed and backup.exists():
                    os.replace(backup, destination)
                raise
            entries.append(
                {
                    "source": str(source),
                    "destination": str(destination),
                    "backup": str(backup),
                    "existed": existed,
                }
            )
            journal["rename_count"] = int(journal.get("rename_count") or 0) + 1
            journal["rollback_method_counts"]["rename"] = int(
                journal["rollback_method_counts"].get("rename") or 0
            ) + 1
    except Exception:
        _rollback_commit_journal(journal)
        raise


def _load_json_object(path: Path) -> dict[str, Any] | None:
    """Load a JSON object for commit/binding checks without raising on stale files."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return dict(payload) if isinstance(payload, Mapping) else None


def _read_state_revision(path: Path) -> str:
    payload = _load_json_object(path)
    return str(payload.get("revision") or "") if payload else ""


def _is_full_artifact_name(name: str) -> bool:
    """Return whether a persisted artifact belongs only to a full audit."""
    return "_full" in Path(str(name)).stem


def _official_local_names(
    stub: str,
    *,
    include_full: bool = True,
) -> tuple[str, ...]:
    names = (
        *(f"{stub}_{level}.json" for level in SUPPORTED_LEVELS),
        *(f"{stub}_{level}_full.json" for level in SUPPORTED_LEVELS),
        *(f"{stub}_{level}_centers.json" for level in SUPPORTED_LEVELS),
        f"{stub}_combined.json",
        f"{stub}_combined_full.json",
        f"{stub}_mt5_display.json",
        f"{stub}_generation.json",
        f"{stub}_bsp_events.json",
        f"{stub}_L0_to_L4_manifest.json",
        f"{stub}_L0_to_L4_provenance.json",
        f"{stub}_L0_to_L4_anomalies.json",
        f"{stub}_L0_to_L4_full.json",
    )
    if include_full:
        return names
    return tuple(name for name in names if not _is_full_artifact_name(name))


def _official_mt5_names(stub: str) -> tuple[str, ...]:
    return (
        *(f"{stub}_{level}.json" for level in SUPPORTED_LEVELS),
        *(f"{stub}_{level}_centers.json" for level in SUPPORTED_LEVELS),
        f"{stub}_mt5_display.json",
        f"{stub}_generation.json",
    )


def _stream_sha256(path: Path) -> tuple[str, int] | None:
    digest = hashlib.sha256()
    size = 0
    try:
        with Path(path).open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
    except OSError:
        return None
    return "sha256:" + digest.hexdigest(), size


def _publication_receipt_path(symbol_dir: Path, stub: str) -> Path:
    return Path(symbol_dir) / f"{stub}_L0_to_L4_publication_receipt.json"


PUBLICATION_RECEIPT_SCHEMA = "sidepath_publication_receipt_v2"


def _receipt_self_revision(payload: Mapping[str, Any]) -> str:
    """Hash the receipt envelope without its self-referential field."""
    body = {
        str(key): value
        for key, value in payload.items()
        if str(key) != "self_revision"
    }
    return _canonical_revision(body)


def _receipt_is_trusted(receipt: Mapping[str, Any]) -> bool:
    """Check that a v2 receipt's metadata and file hashes are self-consistent."""
    if str(receipt.get("schema_version") or "") != PUBLICATION_RECEIPT_SCHEMA:
        return False
    if str(receipt.get("self_revision") or "") != _receipt_self_revision(receipt):
        return False
    generation = str(receipt.get("generation") or "")
    entries = receipt.get("required_files")
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes, bytearray)):
        return False
    for raw in entries:
        if not isinstance(raw, Mapping):
            return False
        if not str(raw.get("scope") or "") or not str(raw.get("name") or ""):
            return False
        digest = str(raw.get("sha256") or "")
        if not digest.startswith("sha256:"):
            return False
        try:
            int(raw.get("size"))
            int(raw.get("mtime_ns"))
        except (TypeError, ValueError):
            return False
        if str(raw.get("generation") or "") != generation:
            return False
    return True


def _receipt_entry_lookup(
    receipt: Mapping[str, Any] | None,
) -> dict[tuple[str, str], Mapping[str, Any]]:
    result: dict[tuple[str, str], Mapping[str, Any]] = {}
    if not isinstance(receipt, Mapping):
        return result
    for raw in receipt.get("required_files") or ():
        if not isinstance(raw, Mapping):
            continue
        scope = str(raw.get("scope") or "")
        name = str(raw.get("name") or "")
        if scope and name:
            result[(scope, name)] = raw
    return result


def _staged_hash_lookup(
    staged_file_hashes: Mapping[str, Any] | None,
    *,
    scope: str,
    name: str,
) -> Mapping[str, Any] | None:
    if not isinstance(staged_file_hashes, Mapping):
        return None
    nested = staged_file_hashes.get(scope)
    if isinstance(nested, Mapping):
        value = nested.get(name)
        if isinstance(value, Mapping):
            return value
    value = staged_file_hashes.get(f"{scope}:{name}")
    return value if isinstance(value, Mapping) else None


def _receipt_file_entry(
    path: Path,
    *,
    scope: str,
    name: str,
    generation: str = "",
    previous: Mapping[str, Any] | None = None,
    previous_trusted: bool = False,
    staged_hash: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Build one v2 entry, reusing trusted hashes only for unchanged stats."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    size = int(stat.st_size)
    mtime_ns = int(stat.st_mtime_ns)
    sha256 = ""
    if isinstance(staged_hash, Mapping):
        try:
            if int(staged_hash.get("size")) == size:
                candidate = str(staged_hash.get("sha256") or "")
                if candidate.startswith("sha256:"):
                    sha256 = candidate
        except (TypeError, ValueError):
            sha256 = ""
    if not sha256 and previous_trusted and isinstance(previous, Mapping):
        try:
            if (
                int(previous.get("size")) == size
                and int(previous.get("mtime_ns")) == mtime_ns
                and str(previous.get("sha256") or "").startswith("sha256:")
            ):
                sha256 = str(previous.get("sha256"))
        except (TypeError, ValueError):
            sha256 = ""
    if not sha256:
        digest = _stream_sha256(path)
        if digest is None:
            return None
        sha256, hashed_size = digest
        if int(hashed_size) != size:
            # A concurrent replacement during hashing is not trusted.  Let
            # the caller fail closed and repair on the next publication.
            return None
    return {
        "scope": str(scope),
        "name": str(name),
        "sha256": sha256,
        "size": size,
        "mtime_ns": mtime_ns,
        "generation": str(generation),
    }


def _build_publication_receipt(
    *,
    symbol_dir: Path,
    mt5_dir: Path,
    audit_dir: Path,
    stub: str,
    manifest: Mapping[str, Any],
    state: Mapping[str, Any],
    market_input_revision: str,
    audit_names: Sequence[str],
    include_full: bool = True,
    generation: str | None = None,
    staged_file_hashes: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    roots = {"local": Path(symbol_dir), "mt5": Path(mt5_dir), "state": Path(symbol_dir), "audit": Path(audit_dir)}
    previous_receipt = _load_json_object(_publication_receipt_path(Path(symbol_dir), stub)) or {}
    previous_trusted = _receipt_is_trusted(previous_receipt)
    previous_entries = _receipt_entry_lookup(previous_receipt)
    receipt_generation = str(
        generation
        or manifest.get("generation_revision")
        or state.get("generation_revision")
        or state.get("revision")
        or manifest.get("revision")
        or ""
    )
    audit_required = tuple(
        str(name)
        for name in audit_names
        if include_full or not _is_full_artifact_name(str(name))
    )
    names: list[tuple[str, str]] = [
        *( ("local", name) for name in _official_local_names(stub, include_full=include_full) ),
        *( ("mt5", name) for name in _official_mt5_names(stub) ),
        ("state", f"{stub}_L0_to_L4_sidepath_state.json"),
        ("state", f"{stub}_bsp_online_state.json"),
        ("state", f"{stub}_bsp_macd_early_warning_state.json"),
        ("state", f"{stub}_bsp_prewatch_state.json"),
        ("state", f"{stub}_market_structure_snapshot.json"),
        *( ("audit", name) for name in audit_required ),
    ]
    required: list[dict[str, Any]] = []
    for scope, name in names:
        entry = _receipt_file_entry(
            roots[scope] / name,
            scope=scope,
            name=name,
            generation=receipt_generation,
            previous=previous_entries.get((scope, name)),
            previous_trusted=previous_trusted,
            staged_hash=_staged_hash_lookup(
                staged_file_hashes,
                scope=scope,
                name=name,
            ),
        )
        if entry is None:
            # Test/embedding publishers may intentionally expose only a
            # narrow subset of the official files.  A production publication
            # never receives a cache proof without this complete receipt.
            return None
        required.append(entry)
    receipt = {
        "schema_version": PUBLICATION_RECEIPT_SCHEMA,
        "stub": str(stub),
        "manifest_revision": str(manifest.get("revision") or ""),
        "input_revision": str(manifest.get("input_revision") or ""),
        "state_revision": str(state.get("revision") or ""),
        "market_input_revision": str(market_input_revision or ""),
        "generation": receipt_generation,
        "includes_full": bool(include_full),
        "required_files": required,
    }
    receipt["self_revision"] = _receipt_self_revision(receipt)
    return receipt


def _cache_proof_is_valid(
    *,
    symbol_dir: Path,
    mt5_dir: Path,
    audit_dir: Path,
    stub: str,
    current_input_revision: str,
    current_market_input_revision: str,
    require_market_input_revision: bool = True,
    verify_required_files: bool = True,
) -> tuple[bool, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Verify the small manifest/state/receipt proof without loading a bundle."""
    manifest = _load_json_object(symbol_dir / f"{stub}_L0_to_L4_manifest.json") or {}
    state = _load_sidepath_state(symbol_dir, stub) or {}
    receipt = _load_json_object(_publication_receipt_path(symbol_dir, stub)) or {}
    if not manifest or not state or not receipt:
        return False, manifest, state, receipt
    official_revision = str(manifest.get("revision") or "")
    if not official_revision:
        return False, manifest, state, receipt
    if str(manifest.get("input_revision") or "") != str(current_input_revision):
        return False, manifest, state, receipt
    if str(receipt.get("manifest_revision") or "") != official_revision:
        return False, manifest, state, receipt
    if require_market_input_revision and str(receipt.get("market_input_revision") or "") != str(current_market_input_revision):
        return False, manifest, state, receipt
    if str(state.get("current_manifest_revision") or "") != official_revision:
        return False, manifest, state, receipt
    if require_market_input_revision and str(state.get("market_input_revision") or "") != str(current_market_input_revision):
        return False, manifest, state, receipt
    # Incremental receipts deliberately omit retained ``*_full`` baselines.
    # A v1 receipt has no policy bit, so keep the historical all-files
    # expectation while it is upgraded to v2.
    include_full = (
        bool(receipt.get("includes_full"))
        if str(receipt.get("schema_version") or "") == PUBLICATION_RECEIPT_SCHEMA
        and "includes_full" in receipt
        else True
    )
    expected = {
        ("local", name)
        for name in _official_local_names(stub, include_full=include_full)
    } | {
        ("mt5", name) for name in _official_mt5_names(stub)
    }
    entries = list(receipt.get("required_files") or [])
    if not verify_required_files:
        audit_manifest = _load_json_object(audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json") or {}
        if str(audit_manifest.get("revision") or "") != official_revision:
            return False, manifest, state, receipt
        return True, manifest, state, receipt
    seen = {(str(row.get("scope") or ""), str(row.get("name") or "")) for row in entries if isinstance(row, Mapping)}
    if not expected.issubset(seen):
        return False, manifest, state, receipt
    roots = {"local": Path(symbol_dir), "mt5": Path(mt5_dir), "state": Path(symbol_dir), "audit": Path(audit_dir)}
    trusted_receipt = _receipt_is_trusted(receipt)
    receipt_generation = str(receipt.get("generation") or "")
    refreshed_entries: list[dict[str, Any]] = []
    receipt_needs_refresh = not trusted_receipt
    for raw in entries:
        if not isinstance(raw, Mapping):
            return False, manifest, state, receipt
        scope = str(raw.get("scope") or "")
        name = str(raw.get("name") or "")
        root = roots.get(scope)
        if root is None or Path(name).name != name:
            return False, manifest, state, receipt
        try:
            expected_size = int(raw.get("size"))
            expected_mtime_ns = int(raw.get("mtime_ns"))
        except (TypeError, ValueError):
            expected_size = -1
            expected_mtime_ns = -1
            receipt_needs_refresh = True
        path = root / name
        try:
            current_stat = path.stat()
        except OSError:
            return False, manifest, state, receipt
        current_size = int(current_stat.st_size)
        current_mtime_ns = int(current_stat.st_mtime_ns)
        digest_value = str(raw.get("sha256") or "")
        unchanged_stats = (
            trusted_receipt
            and expected_size == current_size
            and expected_mtime_ns == current_mtime_ns
            and digest_value.startswith("sha256:")
        )
        if unchanged_stats:
            refreshed_entries.append(dict(raw))
            continue
        # A stat change is scoped to this one file.  Never infer content
        # identity from mtime/size when the old receipt itself is untrusted.
        digest = _stream_sha256(path)
        if (
            digest is None
            or digest[0] != digest_value
            or digest[1] != current_size
        ):
            return False, manifest, state, receipt
        refreshed_entry = dict(raw)
        refreshed_entry.update(
            {
                "scope": scope,
                "name": name,
                "sha256": digest[0],
                "size": current_size,
                "mtime_ns": current_mtime_ns,
                "generation": receipt_generation,
            }
        )
        refreshed_entries.append(refreshed_entry)
        receipt_needs_refresh = True
    audit_manifest = _load_json_object(audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json") or {}
    if str(audit_manifest.get("revision") or "") != official_revision:
        return False, manifest, state, receipt
    if receipt_needs_refresh:
        refreshed_receipt = dict(receipt)
        refreshed_receipt["schema_version"] = PUBLICATION_RECEIPT_SCHEMA
        refreshed_receipt["includes_full"] = bool(include_full)
        refreshed_receipt["generation"] = receipt_generation
        refreshed_receipt["required_files"] = refreshed_entries
        refreshed_receipt["self_revision"] = _receipt_self_revision(refreshed_receipt)
        try:
            _atomic_write_json_file(
                _publication_receipt_path(Path(symbol_dir), stub),
                refreshed_receipt,
            )
        except OSError:
            # The files themselves are valid; a later probe will conservatively
            # rehash until the metadata receipt can be replaced.
            pass
        receipt = refreshed_receipt
    return True, manifest, state, receipt


def _baseline_manifest_revision(previous_manifest: Mapping[str, Any] | None) -> str:
    """Carry the original full baseline across every incremental lifecycle."""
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


def _atomic_write_json_file(path: Path, payload: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def run_sidepath_high_level(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    stub: str,
    symbol_dir: Path | str,
    mt5_dir: Path | str,
    mode: object,
    klines: Sequence[Mapping[str, Any]] | None = None,
    bsp_expire_minutes: int = 30,
    update_mode: str | None = None,
    force_full: bool = False,
    previous_state: Mapping[str, Any] | None = None,
    kline_snapshot: Any | None = None,
) -> dict[str, Any]:
    engine = resolve_higher_level_engine(mode)
    authoritative = _authoritative_engine(engine)
    symbol_dir = Path(symbol_dir)
    mt5_dir = Path(mt5_dir)
    sidepath_stage_timing = _new_sidepath_stage_timing()
    contract_validation_counter = [0]
    effective_force_full = bool(
        force_full
        or str(update_mode or "").lower()
        in {"full", "forced_full", "forced_full_recompute"}
    )

    if engine == "legacy":
        return {
            "engine": engine,
            "status": "disabled",
            "authoritative": authoritative,
            "counts": _empty_counts(),
            "manifest_path": "",
            "quality_gate": {},
            "published_paths": {},
            "signal_status": "disabled",
            "signal_failures": {},
        }

    if engine == "shadow":
        output_dir = symbol_dir / SHADOW_OUTPUT_DIRNAME
        result = run_l0_to_l4_sidepath_job(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            stub=stub,
            output_dir=output_dir,
            mt5_shadow_dir=None,
            mt5_publish_dir=None,
        )
        published_paths = _normalize_published_paths(result.get("mt5_published_paths"))
        if published_paths:
            raise RuntimeError("shadow mode must not publish official MT5 files")
        manifest = result.get("manifest") if isinstance(result, Mapping) else {}
        bundle = _load_bundle(output_dir, stub)
        counts = _counts_from_bundle(bundle) if bundle else _counts_from_manifest(manifest, l0_count=len(l0_segments))
        manifest_path = (
            Path((result.get("paths") or {}).get("manifest"))
            if isinstance(result, Mapping) and isinstance(result.get("paths"), Mapping) and (result.get("paths") or {}).get("manifest")
            else output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json"
        )
        return {
            "engine": engine,
            "status": str(result.get("status") or "complete"),
            "authoritative": authoritative,
            "counts": counts,
            "manifest_path": str(manifest_path),
            "quality_gate": _quality_gate(manifest),
            "published_paths": {},
            "signal_status": "shadow_audit_only",
            "signal_failures": {},
        }

    state_path = symbol_dir / f"{stub}_L0_to_L4_sidepath_state.json"
    previous_state = (
        dict(previous_state)
        if isinstance(previous_state, Mapping)
        else _load_sidepath_state(symbol_dir, stub)
    )
    authoritative_started = time.perf_counter()
    outcome = _authoritative_same_level_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=effective_force_full,
    )
    _record_sidepath_stage(
        sidepath_stage_timing,
        "authoritative_outcome",
        authoritative_started,
    )
    update_mode_value = str(outcome.get("update_mode") or update_mode or "full_recompute")
    requires_full_audit = bool(outcome.get("requires_full_audit"))
    market_started = time.perf_counter()
    current_input_revision = canonical_input_revision(l0_segments)
    current_market_input_revision = canonical_market_input_revision(
        klines,
        base_level=base_level,
        rows_are_proven_closed=True,
        proven_closed_revision=str(
            getattr(getattr(kline_snapshot, "proof", None), "closed_merkle_revision", "") or ""
        ),
    )
    _record_sidepath_stage(sidepath_stage_timing, "market_revision", market_started)
    audit_dir = symbol_dir / SIDEPATH_AUDIT_DIRNAME
    prior_audit_manifest = _load_json_object(
        audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json"
    ) or {}
    if update_mode_value == "stable_noop" and not force_full:
        # A no-op has two layers.  Structure may be unchanged while a newly
        # closed Kline advances the market/observer prefix.  Only when both
        # revisions match is this a true publication cache hit.
        official_manifest_path = symbol_dir / f"{stub}_L0_to_L4_manifest.json"
        proof_valid, official_manifest, current_state, receipt = _cache_proof_is_valid(
            symbol_dir=symbol_dir,
            mt5_dir=mt5_dir,
            audit_dir=audit_dir,
            stub=stub,
            current_input_revision=current_input_revision,
            current_market_input_revision=current_market_input_revision,
        )
        stored_market_input_revision = str(
            current_state.get("market_input_revision")
            or official_manifest.get("market_input_revision")
            or receipt.get("market_input_revision")
            or ""
        )
        if proof_valid and stored_market_input_revision == current_market_input_revision:
            existing_paths: dict[str, str] = {}
            for entry in receipt.get("required_files") or []:
                if not isinstance(entry, Mapping):
                    continue
                scope = str(entry.get("scope") or "")
                name = str(entry.get("name") or "")
                if scope == "local":
                    existing_paths[f"local:{name}"] = str(symbol_dir / name)
                elif scope == "mt5":
                    existing_paths[f"mt5:{name}"] = str(mt5_dir / name)
            signal_payload: dict[str, Any] = {}
            signal_path = symbol_dir / f"{stub}_bsp_events.json"
            loaded_signal = _load_json_object(signal_path)
            if loaded_signal is not None:
                signal_payload = loaded_signal
            online_state = _load_json_object(symbol_dir / f"{stub}_bsp_online_state.json") or {}
            macd_early_state = _load_json_object(
                symbol_dir / f"{stub}_bsp_macd_early_warning_state.json"
            ) or {}
            macd_prewatch_state = _load_json_object(
                symbol_dir / f"{stub}_bsp_prewatch_state.json"
            ) or {}
            snapshot_path = symbol_dir / f"{stub}_market_structure_snapshot.json"
            return {
                "engine": engine,
                "status": "cache_hit",
                "authoritative": authoritative,
                "counts": _counts_from_manifest(
                    official_manifest,
                    l0_count=len(l0_segments),
                ),
                "manifest_path": str(official_manifest_path),
                "quality_gate": _quality_gate(official_manifest),
                "published_paths": existing_paths,
                "signal_status": "cache_hit",
                "signal_failures": {},
                "update_mode": "stable_noop",
                "requires_full_audit": False,
                "current_bundle_source": "publication_receipt",
                "current_bundle": None,
                "incremental_diagnostics": dict(outcome.get("diagnostics") or {}),
                "state_path": str(state_path),
                "state_revision": str(current_state.get("revision") or ""),
                "market_input_revision": current_market_input_revision,
                "rollback_method": "disk_hardlink_or_copy2",
                "cache_proof": "manifest_state_receipt_streaming_hash",
                "online_state_path": str(symbol_dir / f"{stub}_bsp_online_state.json"),
                "online_state": online_state,
                "market_structure_snapshot_path": str(snapshot_path),
                "macd_early_warning_state_path": str(
                    symbol_dir / f"{stub}_bsp_macd_early_warning_state.json"
                ),
                "macd_early_warning_state": macd_early_state,
                "macd_prewatch_state_path": str(
                    symbol_dir / f"{stub}_bsp_prewatch_state.json"
                ),
                "macd_prewatch_state": macd_prewatch_state,
                "signal_payloads": {"bsp_events": signal_payload} if signal_payload else {},
                "sidepath_stage_timing": dict(sidepath_stage_timing),
                "contract_validation_calls": int(contract_validation_counter[0]),
            }
        if stored_market_input_revision and stored_market_input_revision != current_market_input_revision:
            update_mode_value = "structure_noop_market_refresh"
        else:
            update_mode_value = "structure_noop_republish"
        requires_full_audit = False
    next_state_to_commit = bind_market_input_revision(
        dict(outcome.get("next_state") or {}),
        current_market_input_revision,
    )
    # A stable structural input can still require a publication repair (for
    # example, one MT5 file is missing) or a market-observer refresh.  The
    # recursive builder's stable report is state-shaped and may not satisfy
    # the public pending-edge contract after root canonicalisation.  Reuse the
    # persisted compact bundle in that exceptional path instead of rerunning
    # the recursive classifier or manufacturing a new pending seam.  The
    # bundle is only loaded after the receipt proof failed; normal cache hits
    # remain metadata-only.
    bundle_source = "authoritative_outcome"
    raw_bundle = dict(outcome["bundle"])
    if update_mode_value in {"structure_noop_market_refresh", "structure_noop_republish"}:
        compact_bundle = _load_bundle(symbol_dir, stub)
        compact_manifest = (
            compact_bundle.get("manifest")
            if isinstance(compact_bundle, Mapping)
            else None
        )
        compact_input_matches = bool(
            isinstance(compact_manifest, Mapping)
            and str(compact_manifest.get("input_revision") or "")
            == str(current_input_revision)
        )
        if compact_input_matches:
            compact_validation_started = time.perf_counter()
            contract_validation_counter[0] += 1
            compact_validation = validate_l0_to_l4_sidepath_bundle(
                prepare_official_same_level_bundle(compact_bundle)
            )
            _record_sidepath_stage(
                sidepath_stage_timing,
                "contract_validation",
                compact_validation_started,
            )
            if bool(compact_validation.get("passed")):
                raw_bundle = dict(compact_bundle)
                bundle_source = "compact_bundle"
    raw_manifest = dict(raw_bundle.get("manifest") or {})
    raw_manifest["audit_lifecycle"] = audit_lifecycle_metadata(
        update_mode=update_mode_value,
        requires_full_audit=requires_full_audit,
        current_input_revision=current_input_revision,
        state_revision=str(next_state_to_commit.get("revision") or ""),
        baseline_manifest_revision=(
            _baseline_manifest_revision(prior_audit_manifest)
            if not requires_full_audit
            else ""
        ),
    )
    raw_manifest["baseline_not_current"] = bool(not requires_full_audit)
    raw_manifest["requires_full_audit"] = requires_full_audit
    raw_manifest["input_revision"] = current_input_revision
    raw_manifest["input_segment_count"] = len(l0_segments)
    raw_manifest["update_mode"] = update_mode_value
    raw_manifest["state_revision"] = str(next_state_to_commit.get("revision") or "")
    raw_manifest["market_input_revision"] = current_market_input_revision
    raw_bundle["manifest"] = raw_manifest
    bundle = prepare_official_same_level_bundle(raw_bundle)
    contract_validation_started = time.perf_counter()
    contract_validation_counter[0] += 1
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    _record_sidepath_stage(
        sidepath_stage_timing,
        "contract_validation",
        contract_validation_started,
    )
    if not bool(validation.get("passed")):
        errors = "; ".join(str(item) for item in (validation.get("errors") or [])[:10])
        if klines:
            # Validation failures are not publications.  Observers receive a
            # blocked record in the same deferred workspace used by the
            # normal transaction, then the workspace is discarded so no
            # online/sidecar cursor advances on an uncommitted bundle.
            blocked_stage_dir = symbol_dir / f".{stub}.blocked_state_stage.{os.getpid()}"
            if blocked_stage_dir.exists():
                shutil.rmtree(blocked_stage_dir, ignore_errors=True)
            blocked_stage_dir.mkdir(parents=True, exist_ok=True)
            blocked_online_path = _stage_state_path(
                symbol_dir / f"{stub}_bsp_online_state.json", blocked_stage_dir
            )
            blocked_macd_path = _stage_state_path(
                symbol_dir / f"{stub}_bsp_macd_early_warning_state.json",
                blocked_stage_dir,
            )
            blocked_bundle = {
                "schema_version": "chan_bsp_events_v1",
                "status": "unavailable",
                "reason": "official_sidepath_contract_validation_failed",
                "official_engine": "sidepath_same_level",
                "input_validation": deepcopy(dict(validation)),
                "symbol": str(symbol).strip().upper(),
                "base_level": str(base_level).strip().upper(),
                "snapshot_revision": _canonical_revision(
                    {
                        "official_bundle": bundle,
                        "contract_validation": validation,
                    }
                ),
                "events": [],
                "prospective_tail_setups": [],
            }
            try:
                blocked_online_state = _observe_official_bsp_prefix(
                    event_bundle=blocked_bundle,
                    symbol=symbol,
                    base_level=base_level,
                    state_path=blocked_online_path,
                    klines=klines or (),
                )
                _observe_macd_early_warning_prefix(
                    event_bundle=blocked_bundle,
                    symbol=symbol,
                    base_level=base_level,
                    state_path=blocked_macd_path,
                    formal_online_state=blocked_online_state,
                    klines=klines or (),
                )
            finally:
                shutil.rmtree(blocked_stage_dir, ignore_errors=True)
        raise RuntimeError(f"sidepath contract validation failed: {errors or 'unknown validation error'}")

    contract_proof = ValidatedSidepathContractProof.from_validation(
        bundle,
        validation,
    )

    state_stage_dir = symbol_dir / f".{stub}.production_state_stage.{os.getpid()}"
    if state_stage_dir.exists():
        shutil.rmtree(state_stage_dir, ignore_errors=True)
    state_stage_dir.mkdir(parents=True, exist_ok=True)
    online_state_path = symbol_dir / f"{stub}_bsp_online_state.json"
    online_state_stage_path = _stage_state_path(online_state_path, state_stage_dir)
    macd_early_warning_state_path = symbol_dir / f"{stub}_bsp_macd_early_warning_state.json"
    macd_early_warning_stage_path = _stage_state_path(
        macd_early_warning_state_path, state_stage_dir
    )
    macd_prewatch_state_path = symbol_dir / f"{stub}_bsp_prewatch_state.json"
    macd_prewatch_stage_path = _stage_state_path(macd_prewatch_state_path, state_stage_dir)
    audit_stage_dir = state_stage_dir / SIDEPATH_AUDIT_DIRNAME
    audit_started = time.perf_counter()
    try:
        if requires_full_audit:
            # Historical callable shape remains available to test/embedding
            # adapters; production writer supports the explicit no-full mode.
            written_paths = write_l0_to_l4_delivery(bundle, output_dir=audit_stage_dir, stub=stub)
        else:
            written_paths = write_l0_to_l4_delivery(
                bundle,
                output_dir=audit_stage_dir,
                stub=stub,
                write_full=False,
            )
        _record_sidepath_stage(sidepath_stage_timing, "audit_stage", audit_started)
    except Exception:
        _record_sidepath_stage(sidepath_stage_timing, "audit_stage", audit_started)
        shutil.rmtree(state_stage_dir, ignore_errors=True)
        raise
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(
        symbol=symbol,
        base_level=base_level,
        state_path=online_state_stage_path,
    )
    from chan_bsp.online.journal import atomic_write_state

    def _stage_write(path: Path, payload: Mapping[str, Any]) -> None:
        try:
            atomic_write_state(path, dict(payload))
        except Exception:
            shutil.rmtree(state_stage_dir, ignore_errors=True)
            raise

    prior_anchor_ledger = [
        dict(row)
        for row in (
            observer.snapshot().get("realtime_first_class_anchor_ledger") or []
        )
        if isinstance(row, Mapping)
    ]
    try:
        signal_bundle = build_sidepath_signal_payloads(
            bundle,
            symbol=symbol,
            base_level=base_level,
            klines=klines,
            first_class_anchor_ledger=prior_anchor_ledger,
            expire_minutes=bsp_expire_minutes,
            _closed_prefix_proven=True,
            kline_generation_revision=str(
                getattr(kline_snapshot, "generation_revision", "") or ""
            ),
            kline_time_index=(
                getattr(kline_snapshot, "closed_time_index", None)
                if kline_snapshot is not None
                else None
            ),
            kline_order_revision=str(
                getattr(getattr(kline_snapshot, "proof", None), "closed_merkle_revision", "") or ""
            ),
            kline_tail_time=(
                (getattr(kline_snapshot, "time_index", None) or [None])[-1]
                if kline_snapshot is not None
                else None
            ),
            _macd_force_full=effective_force_full,
            _contract_proof=contract_proof,
            _stage_timing=sidepath_stage_timing,
            _contract_validation_counter=contract_validation_counter,
        )
    except Exception:
        shutil.rmtree(state_stage_dir, ignore_errors=True)
        raise
    online_observers_started = time.perf_counter()
    try:
        online_state = _observe_official_bsp_prefix(
            event_bundle=signal_bundle["bsp_events"],
            symbol=symbol,
            base_level=base_level,
            state_path=online_state_stage_path,
            klines=klines or (),
        )
    except Exception as exc:
        signal_bundle.setdefault("signal_failures", {})["online_observer"] = str(exc)
        signal_bundle["signal_status"] = "warning"
        from chan_bsp.market_structure_snapshot import (
            build_blocked_structure_snapshot,
        )

        online_state = {
            "schema_version": "chan_bsp_online_state_v1",
            "scope": {"symbol": str(symbol).upper(), "base_level": str(base_level).upper()},
            "observation_status": "blocked",
            "observation_reason": f"online_observer_failed: {exc}",
            "current_decision": {"emitted": False, "signal": None},
            "market_structure_snapshot": (
                build_blocked_structure_snapshot(
                    symbol=symbol,
                    base_level=base_level,
                    clock={},
                    reason="online_observer_failed",
                    details={
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                )
            ),
            "open_setups": [],
            "signal_journal": [],
            "outbox": [],
            "historical_annotations": [],
            "realtime_first_class_anchor_ledger": prior_anchor_ledger,
        }
    # Keep the returned observer snapshot and staged on-disk state identical;
    # the destination is committed only after publication below.
    _stage_write(online_state_stage_path, online_state)
    if "macd_early_warning_observations" in signal_bundle["bsp_events"]:
        try:
            macd_early_warning_state = _observe_macd_early_warning_prefix(
                event_bundle=signal_bundle["bsp_events"],
                symbol=symbol,
                base_level=base_level,
                state_path=macd_early_warning_stage_path,
                formal_online_state=online_state,
                klines=klines or (),
            )
        except Exception as exc:
            signal_bundle.setdefault("signal_failures", {})[
                "macd_early_warning_observer"
            ] = str(exc)
            signal_bundle["signal_status"] = "warning"
            macd_early_warning_state = {
                "schema_version": (
                    "chan_bsp_macd_early_warning_state_v1"
                ),
                "scope": {
                    "symbol": str(symbol).upper(),
                    "base_level": str(base_level).upper(),
                },
                "observation_status": "blocked",
                "observation_reason": (
                    "macd_early_warning_observer_failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "last_clock": {},
                "open_predictions": [],
                "journal": [],
                "alerts": [],
                "current_advisory": {
                    "alerted": False,
                    "alert": None,
                    "visible_prediction_ids": [],
                },
            }
        _stage_write(macd_early_warning_stage_path, macd_early_warning_state)
    else:
        macd_early_warning_state = {
            "schema_version": "chan_bsp_macd_early_warning_state_v1",
            "scope": {
                "symbol": str(symbol).upper(),
                "base_level": str(base_level).upper(),
            },
            "observation_status": "not_requested",
            "observation_reason": (
                "event_bundle_has_no_macd_early_warning_lane"
            ),
            "last_clock": {},
            "open_predictions": [],
            "journal": [],
            "alerts": [],
            "current_advisory": {
                "alerted": False,
                "alert": None,
                "visible_prediction_ids": [],
            },
        }
    macd_prewatch_state_needs_write = False
    if "macd_prewatch_warning_observations" in signal_bundle["bsp_events"]:
        try:
            macd_prewatch_state = _observe_macd_prewatch_prefix(
                event_bundle=signal_bundle["bsp_events"],
                symbol=symbol,
                base_level=base_level,
                state_path=macd_prewatch_stage_path,
                formal_online_state=online_state,
                klines=klines or (),
            )
        except Exception as exc:
            signal_bundle.setdefault("signal_failures", {})[
                "macd_prewatch_observer"
            ] = str(exc)
            signal_bundle["signal_status"] = "warning"
            macd_prewatch_state = {
                "schema_version": (
                    "chan_bsp_macd_prewatch_warning_state_v1"
                ),
                "scope": {
                    "symbol": str(symbol).upper(),
                    "base_level": str(base_level).upper(),
                },
                "observation_status": "blocked",
                "observation_reason": (
                    "macd_prewatch_observer_failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "last_clock": {},
                "open_predictions": [],
                "journal": [],
                "alerts": [],
                "current_advisory": {
                    "alerted": False,
                    "alert": None,
                    "visible_prediction_ids": [],
                },
            }
            macd_prewatch_state_needs_write = True
    else:
        macd_prewatch_state = {
            "schema_version": "chan_bsp_macd_prewatch_warning_state_v1",
            "scope": {
                "symbol": str(symbol).upper(),
                "base_level": str(base_level).upper(),
            },
            "observation_status": "not_requested",
            "observation_reason": (
                "event_bundle_has_no_macd_prewatch_warning_lane"
            ),
            "last_clock": {},
            "open_predictions": [],
            "journal": [],
            "alerts": [],
            "current_advisory": {
                "alerted": False,
                "alert": None,
                "visible_prediction_ids": [],
            },
        }
        macd_prewatch_state_needs_write = True
    _record_sidepath_stage(
        sidepath_stage_timing,
        "online_observers",
        online_observers_started,
    )
    signal_payloads = {"bsp_events": signal_bundle["bsp_events"]}

    # Every observer/state/snapshot write remains in the private stage until
    # local and MT5 publication succeeds.  This is the production transaction
    # boundary: a failed publisher cannot advance any next-cycle cursor.
    sidepath_state_stage_path = _stage_state_path(state_path, state_stage_dir)
    snapshot_path = symbol_dir / f"{stub}_market_structure_snapshot.json"
    snapshot_stage_path = _stage_state_path(snapshot_path, state_stage_dir)
    market_structure_snapshot = _select_market_structure_snapshot_for_export(
        online_state=online_state,
        event_bundle=signal_bundle["bsp_events"],
        symbol=symbol,
        base_level=base_level,
    )
    if macd_prewatch_state_needs_write:
        _stage_write(macd_prewatch_stage_path, macd_prewatch_state)
    _stage_write(snapshot_stage_path, market_structure_snapshot)

    # ``next_state_to_commit`` was bound to the closed-market revision before
    # bundle preparation; preserve that self-hashed state through publication.
    next_state_to_commit = bind_market_input_revision(
        next_state_to_commit,
        current_market_input_revision,
    )
    next_state_to_commit["current_manifest_revision"] = str(
        (bundle.get("manifest") or {}).get("revision") or ""
    )
    _stage_write(sidepath_state_stage_path, next_state_to_commit)

    # The official publisher retains its own rename journal until this outer
    # transaction commits.  State/audit files use the same-volume journal
    # below; no old destination is copied or hardlinked.
    commit_journal = _begin_commit_journal(symbol_dir, stub=stub)
    publication_journal: Mapping[str, Any] | None = None
    publication: Mapping[str, Any]
    try:
        official_publish_started = time.perf_counter()
        # Historical embedding/test publishers may not expose the newer
        # journal, write_full, or proof keywords.  Production takes the first
        # branch and reuses the process-local proof.
        publish_kwargs: dict[str, Any] = {
            "output_dir": symbol_dir,
            "stub": stub,
            "mt5_dir": mt5_dir,
            "write_full": bool(requires_full_audit),
            "defer_cleanup": True,
            "signal_payloads": signal_payloads,
            "contract_proof": contract_proof,
        }
        try:
            while True:
                try:
                    publication = publish_official_same_level_bundle(
                        bundle,
                        **publish_kwargs,
                    )
                    break
                except TypeError as exc:
                    message = str(exc)
                    removed = False
                    for keyword in ("contract_proof", "defer_cleanup", "write_full"):
                        if keyword in publish_kwargs and keyword in message:
                            publish_kwargs.pop(keyword, None)
                            removed = True
                            break
                    if not removed:
                        raise
        finally:
            _record_sidepath_stage(
                sidepath_stage_timing,
                "official_publish",
                official_publish_started,
            )

        raw_publication_journal = publication.get("publication_journal")
        if isinstance(raw_publication_journal, Mapping):
            publication_journal = raw_publication_journal

        # Commit the staged audit/current sidepath files and every observer
        # cursor only after the publisher returned successfully.  Each old
        # destination is renamed to a same-volume rollback name at commit.
        staged_pairs: list[tuple[Path, Path]] = []
        for staged_path in (written_paths or {}).values():
            source = Path(staged_path)
            staged_pairs.append((source, audit_dir / source.name))
        staged_pairs.extend(
            [
                (online_state_stage_path, online_state_path),
                (macd_early_warning_stage_path, macd_early_warning_state_path),
                (macd_prewatch_stage_path, macd_prewatch_state_path),
                (sidepath_state_stage_path, state_path),
                (snapshot_stage_path, snapshot_path),
            ]
        )
        _commit_staged_files(commit_journal, staged_pairs)
        receipt_started = time.perf_counter()
        receipt_path = _publication_receipt_path(symbol_dir, stub)
        receipt_payload = _build_publication_receipt(
            symbol_dir=symbol_dir,
            mt5_dir=mt5_dir,
            audit_dir=audit_dir,
            stub=stub,
            manifest=bundle.get("manifest") or {},
            state=next_state_to_commit,
            market_input_revision=current_market_input_revision,
            # Incremental generations intentionally omit retained full
            # baselines from the required set; a forced/full generation owns
            # and records those artifacts again.
            include_full=bool(requires_full_audit),
            generation=str(
                dict(bundle.get("mt5_generation") or {}).get("revision") or ""
            ),
            staged_file_hashes=(
                publication.get("staged_file_hashes")
                if isinstance(publication, Mapping)
                else None
            ),
            audit_names=sorted(
                path.name
                for path in audit_dir.glob(f"{stub}_*")
                if path.is_file()
            ),
        )
        if receipt_payload is not None:
            receipt_stage_path = state_stage_dir / f".{receipt_path.name}.staged"
            _atomic_write_json_file(receipt_stage_path, receipt_payload)
            _commit_staged_files(
                commit_journal,
                [(receipt_stage_path, receipt_path)],
            )
        _record_sidepath_stage(sidepath_stage_timing, "receipt", receipt_started)
    except Exception:
        _rollback_commit_journal(commit_journal)
        _rollback_publication_journal(publication_journal)
        raise
    else:
        _finalize_commit_journal(commit_journal)
        _finalize_publication_journal(publication_journal)
    finally:
        shutil.rmtree(state_stage_dir, ignore_errors=True)

    published_paths = {
        **{
            f"local:{key}": str(path)
            for key, path in dict(publication.get("published_paths") or {}).items()
        },
        **{
            f"mt5:{key}": str(path)
            for key, path in dict(publication.get("mt5_published_paths") or {}).items()
        },
        "local:market_structure_snapshot": str(snapshot_path),
    }
    receipt_path = _publication_receipt_path(symbol_dir, stub)
    if receipt_path.is_file():
        published_paths["local:publication_receipt"] = str(receipt_path)
    manifest = bundle.get("manifest") if isinstance(bundle, Mapping) else {}
    return {
        "engine": engine,
        "status": "published",
        "authoritative": authoritative,
        "counts": _counts_from_bundle(bundle),
        "manifest_path": str(audit_dir / Path(written_paths["manifest"]).name),
        "quality_gate": _quality_gate(manifest),
        "published_paths": published_paths,
        "signal_status": str(signal_bundle.get("signal_status") or "ok"),
        "signal_failures": dict(signal_bundle.get("signal_failures") or {}),
        "update_mode": update_mode_value,
        "current_bundle_source": bundle_source,
        "requires_full_audit": requires_full_audit,
        "incremental_diagnostics": dict(outcome.get("diagnostics") or {}),
        "state_path": str(state_path),
        "state_revision": str(next_state_to_commit.get("revision") or ""),
        "market_input_revision": current_market_input_revision,
        "rollback_method": "same_volume_rename_journal",
        "cache_proof": "manifest_state_receipt_streaming_hash",
        "rollback_snapshot_bytes_on_disk": 0,
        "rollback_snapshot_in_memory_bytes": 0,
        "rollback_snapshot_method_counts": dict(
            commit_journal.get("rollback_method_counts") or {}
        ),
        "online_state_path": str(online_state_path),
        "online_state": online_state,
        "market_structure_snapshot_path": str(
            snapshot_path
        ),
        "macd_early_warning_state_path": str(
            macd_early_warning_state_path
        ),
        "macd_early_warning_state": macd_early_warning_state,
        "macd_prewatch_state_path": str(macd_prewatch_state_path),
        "macd_prewatch_state": macd_prewatch_state,
        "signal_payloads": signal_payloads,
        "sidepath_stage_timing": dict(sidepath_stage_timing),
        "contract_validation_calls": int(contract_validation_counter[0]),
    }


__all__ = [
    "AUTHORITATIVE_ENGINE_BY_MODE",
    "HIGHER_LEVEL_ENGINES",
    "REPO_ROOT",
    "SIDEPATH_AUDIT_DIRNAME",
    "SHADOW_OUTPUT_DIRNAME",
    "SUPPORTED_LEVELS",
    "VER5_SRC",
    "ValidatedSidepathContractProof",
    "build_sidepath_signal_payloads",
    "canonical_market_input_revision",
    "publish_official_same_level_bundle",
    "resolve_higher_level_engine",
    "run_sidepath_high_level",
]
