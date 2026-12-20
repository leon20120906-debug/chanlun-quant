from __future__ import annotations

import json
import gzip
import calendar
import hashlib
import math
import os
import shutil
import tempfile
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp.live_generator.common import RULES_REVISION as BSP_RULES_REVISION
from mt5_rule_source import activate_mt5_rule_source
from mt5_sync_support.failure_classification import MARKET_FRONTIER_BLOCKED, classify_failure
from mt5_sync_support.frontier_waiting import (
    MarketFrontierWaiting,
    create_rebaseline_waiting,
    create_waiting,
    load_waiting,
    clear_waiting,
)

HIGHER_LEVEL_ENGINES = ("sidepath",)
AUTHORITATIVE_ENGINE_BY_MODE = {
    "sidepath": "sidepath_same_level",
}
SUPPORTED_LEVELS = ("L0", "L1", "L2", "L3", "L4")
SIDEPATH_AUDIT_DIRNAME = "sidepath_audit"
SIDEPATH_FAILURE_DIAGNOSTICS_DIRNAME = "logs"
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


class SidepathContractFailure(RuntimeError):
    failure_class = "deterministic_contract"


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


# V8 has one flat delivery source.  The old ``VER5_*`` names remain exported
# solely as compatibility aliases for embedding tests and operator scripts;
# they are fixed mappings, not a legacy-tree discovery mechanism.
REPO_ROOT = Path(__file__).resolve().parents[3]
VER5_SRC = activate_mt5_rule_source(REPO_ROOT)
if not VER5_SRC.is_dir():
    raise RuntimeError(f"V8 delivery source is missing: {VER5_SRC}")

from chan_bsp.macd_input import (  # noqa: E402
    KlinePrefixView,
    _make_verified_closed_prefix_view,
    make_macd_cache_key,
)

from chan_recursive_engine.production_api import (  # noqa: E402
    MT5_L2_OUTPUT_SCOPE,
    ValidatedSidepathContractProof,
    audit_lifecycle_metadata,
    bind_market_context as bind_market_input_revision,
    build_authoritative_sidepath_outcome as build_authoritative_l0_to_l4_outcome,
    build_official_sidepath_snapshot as build_l0_to_l4_delivery,
    canonical_input_revision,
    load_current_sidepath_bundle as _load_current_sidepath_bundle,
    mt5_sidepath_algorithm_revision,
    publish_official_sidepath_bundle as _publish_official_sidepath_bundle,
    run_sidepath_job as run_l0_to_l4_sidepath_job,
    sidepath_algorithm_revision,
    validate_l0_to_l4_sidepath_bundle,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_recursive import (  # noqa: E402
    validate_same_level_state,
)
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_rule_revision  # noqa: E402
from mt5_sync_support.closed_bars import select_proven_closed_rows  # noqa: E402
from mt5_sync_support.kline_cache_store import chunk_merkle_revision  # noqa: E402
from mt5_sync_support.fractal_publication import ANALYSIS_PATH as MT5_L1_ANALYSIS_PATH
from mt5_sync_support.live_bsp_publication import build_live_publication, live_signal_revision
from mt5_sync_support.sidepath_transaction import (  # noqa: E402
    SidepathPublicationTransaction,
    assert_recovery_summary_clean,
    commit_transaction_group,
    recover_incomplete_sidepath_transactions,
)
from mt5_sync_support.runtime_lock import (  # noqa: E402
    SidepathRuntimeGuard,
)
from mt5_sync_support.initialization_recovery import (  # noqa: E402
    CACHE_ONLY_NO_FORMAL,
    DAMAGED_FORMAL_HISTORY,
    NO_CACHE_NO_FORMAL,
    VALID_FORMAL_BASELINE,
    VALID_FORMAL_NO_L2,
    append_initialization_event,
    formal_evidence_inventory,
    formal_evidence_paths,
    open_initialization_failure_id,
    recover_initialization_failures,
)
from chan_recursive_engine.production_api import (  # noqa: E402
    OFFICIAL_ENGINE as SIDEPATH_OFFICIAL_ENGINE,
    finalize_publication_journal as _finalize_publication_journal,
    prepare_official_same_level_bundle,
    prepare_validated_official_sidepath_bundle,
    rollback_publication_journal as _rollback_publication_journal,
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
    return _publish_official_sidepath_bundle(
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
    engine = str(value or "sidepath").strip().lower()
    if engine not in HIGHER_LEVEL_ENGINES:
        raise ValueError(
            "higher_level_engine must be sidepath; legacy and shadow have been removed, "
            f"got: {value!r}"
        )
    return engine


_SIGNAL_VIEW_KEYS = (
    "schema_version",
    "symbol",
    "base_level",
    "status",
    "levels",
    "centers_by_level",
    "watch_centers_by_level",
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


def _fractal_signal_revision() -> str:
    from .native_evidence import publication_evidence_revision
    return publication_evidence_revision(live_signal_revision())


def build_sidepath_signal_payloads(
    bundle: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]] | None = None,
    terminal_source: Mapping[str, Any] | None = None,
    l0_segments: Sequence[Mapping[str, Any]] | None = None,
    _include_mt5_fractal_signals: bool = False,
    first_class_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    l0_trend_turn_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    prior_trade_opportunities: Sequence[Mapping[str, Any]] = (),
    expire_minutes: int = 30,
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
    _closed_prefix_proven: bool = False,
    kline_generation_revision: str = "",
    kline_time_index: Sequence[datetime] | None = None,
    kline_order_revision: str = "",
    kline_chunk_digests: Sequence[str] | None = None,
    kline_tail_time: datetime | None = None,
    _macd_force_full: bool = False,
    _contract_proof: ValidatedSidepathContractProof | None = None,
    _stage_timing: dict[str, float] | None = None,
    _contract_validation_counter: list[int] | None = None,
) -> dict[str, Any]:
    """Build research/stock outer candidates, never MT5 alerts."""
    if _include_mt5_fractal_signals:
        raise ValueError("MT5 uses the right-edge live generator only")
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
                    algorithm_revision=(
                        mt5_sidepath_algorithm_revision()
                        if (bundle.get("manifest") or {}).get("output_scope") == MT5_L2_OUTPUT_SCOPE
                        else sidepath_algorithm_revision()
                    ),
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
                terminal_source=terminal_source,
                symbol=symbol,
                base_level=base_level,
                klines=kline_rows,
                expire_minutes=max(1, int(expire_minutes or 30)),
                contract_validation=contract_validation,
                first_class_anchor_ledger=list(first_class_anchor_ledger or []),
                l0_trend_turn_anchor_ledger=list(
                    l0_trend_turn_anchor_ledger or []
                ),
                prior_trade_opportunities=prior_trade_opportunities,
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
        if level in {"L3", "L4"} and (bundle.get("manifest") or {}).get("output_scope") == MT5_L2_OUTPUT_SCOPE:
            continue  # L3 rows only prove the L2 centers' completed parents.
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
        if next_level in {"L3", "L4"} and manifest.get("output_scope") == MT5_L2_OUTPUT_SCOPE:
            continue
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
    tail_scope_baseline: Mapping[str, Any] | None = None,
    incremental_window_start: str | None = None,
    frozen_baseline_proof: Mapping[str, Any] | None = None,
    unpublished_baseline_proof: Any | None = None,
    unpublished_baseline_input_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Use the shared classifier through L2, without drawing its L3 evidence."""
    return build_authoritative_l0_to_l4_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
        tail_scope_baseline=tail_scope_baseline,
        output_scope=MT5_L2_OUTPUT_SCOPE,
        # Preserve higher_level's established monkeypatch/embedding seam.
        builder=build_l0_to_l4_delivery,
        **({"incremental_window_start": incremental_window_start} if incremental_window_start else {}),
        **({"frozen_baseline_proof": frozen_baseline_proof} if frozen_baseline_proof else {}),
        **({"unpublished_baseline_proof": unpublished_baseline_proof} if unpublished_baseline_proof else {}),
        **(
            {"unpublished_baseline_input_rows": unpublished_baseline_input_rows}
            if unpublished_baseline_input_rows is not None
            else {}
        ),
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


def _retired_mt5_advisory(schema: str, symbol: str, base_level: str) -> dict[str, Any]:
    return {
        "schema_version": schema, "scope": {"symbol": symbol.upper(), "base_level": base_level.upper()},
        "observation_status": "retired", "observation_reason": MT5_L1_ANALYSIS_PATH,
        "last_clock": {}, "open_predictions": [], "predictions": {}, "journal": [], "alerts": [],
        "current_advisory": {"alerted": False, "alert": None, "visible_prediction_ids": []},
    }


def _stage_state_path(current_path: Path, stage_dir: Path) -> Path:
    """Copy the prior observer state into a private deferred-commit path."""
    staged = stage_dir / current_path.name
    staged.parent.mkdir(parents=True, exist_ok=True)
    if current_path.is_file():
        shutil.copyfile(current_path, staged)
    return staged


def _begin_commit_journal(root: Path, *, stub: str) -> dict[str, Any]:
    """Compatibility facade over the canonical sidepath transaction journal.

    ``higher_level`` only coordinates staged pairs; rename/rollback/recovery
    ownership lives in :class:`SidepathPublicationTransaction`.
    """
    transaction = SidepathPublicationTransaction(root, stub=stub, label="production")
    return {
        "transaction": transaction,
        "rollback_dir": transaction.rollback_dir,
        "entries": [],
        "rename_count": 0,
        "rollback_bytes_on_disk": 0,
        "rollback_method_counts": {"rename": 0},
    }


def _rollback_commit_journal(journal: Mapping[str, Any] | None) -> None:
    if not isinstance(journal, Mapping):
        return
    transaction = journal.get("transaction")
    if isinstance(transaction, SidepathPublicationTransaction):
        transaction.abort()
    if isinstance(journal, dict):
        journal["entries"] = []
        journal["rollback_bytes_on_disk"] = 0


def _finalize_commit_journal(journal: Mapping[str, Any] | None) -> None:
    if not isinstance(journal, Mapping):
        return
    transaction = journal.get("transaction")
    if isinstance(transaction, SidepathPublicationTransaction):
        transaction.finalize()


def _commit_staged_files(
    journal: dict[str, Any],
    staged_pairs: Sequence[tuple[Path, Path]],
) -> None:
    """Delegate staged renames to the canonical transaction boundary."""
    transaction = journal.get("transaction")
    if not isinstance(transaction, SidepathPublicationTransaction):
        raise TypeError("commit journal is missing SidepathPublicationTransaction")
    pairs = [
        (Path(source), Path(destination))
        for source, destination in staged_pairs
        if Path(source).resolve() != Path(destination).resolve()
    ]
    transaction.commit(pairs)
    entries = journal.setdefault("entries", [])
    for entry in transaction.entries:  # compatibility diagnostics only
        if entry not in entries:
            entries.append(dict(entry))
    journal["rename_count"] = len(entries)
    journal["rollback_method_counts"] = {"rename": len(entries)}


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
        f"{stub}_fractal_bsp.json",
        f"{stub}_L0_to_L4_manifest.json",
        f"{stub}_L0_to_L4_provenance.json",
        f"{stub}_L0_to_L4_anomalies.json",
        f"{stub}_L0_to_L4_full.json",
    )
    if include_full:
        return names
    return tuple(name for name in names if not _is_full_artifact_name(name))


def _stage_retired_nesting_display(*, rule_revision, last_clock, mt5_dir, stub, publication_journal, symbol):
    """Clear legacy markers in the same transaction as the current display."""
    group = publication_journal.get("transaction_group")
    if not isinstance(group, Mapping):
        raise RuntimeError("live positioning display requires the publication transaction group")
    transaction = SidepathPublicationTransaction(Path(mt5_dir), stub=stub, label="live_nesting_display")
    transaction.bind_transaction_group(group)
    # Register before the first rename, so any later failure restores this file.
    publication_journal["transactions"] = [
        *publication_journal.get("transactions", []), {"canonical_transaction": transaction}
    ]
    destination = Path(mt5_dir) / f"{stub}_live_nesting.json"
    payload = {
        "schema_version": "chan_live_nesting_display_v1", "formal_bsp": False,
        "symbol": symbol, "execution_allowed": False, "rules_revision": rule_revision,
        "last_clock": last_clock, "data_clock": last_clock.get("as_of_bar_close_time"),
        "status_reason": "use_v70_live_bsp", "observation_status": "retired",
        "display_markers": [], "internal_evaluations": [],
    }
    staged = transaction.stage_json(destination, payload)
    transaction.commit([(staged, destination)])
    return destination


def _official_mt5_names(stub: str) -> tuple[str, ...]:
    return (
        *(f"{stub}_{level}.json" for level in SUPPORTED_LEVELS),
        *(f"{stub}_{level}_centers.json" for level in SUPPORTED_LEVELS),
        f"{stub}_mt5_display.json",
        f"{stub}_generation.json",
        f"{stub}_live_nesting.json",
        f"{stub}_fractal_bsp.json",
        f"{stub}_bsp_chart.json",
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
PUBLICATION_FILE_CONTRACT_VERSION = 3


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
    signal_evidence_pending: bool = False,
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
        ("state", f"{stub}_fractal_bsp_state.json"),
        ("state", f"{stub}_live_bsp.json"),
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
        "file_contract_version": PUBLICATION_FILE_CONTRACT_VERSION,
        "bsp_rules_revision": BSP_RULES_REVISION,
        "bsp_analysis_path": MT5_L1_ANALYSIS_PATH,
        "signal_evidence_pending": signal_evidence_pending,
        "fractal_signal_revision": _fractal_signal_revision(),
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


def _bsp_receipt_rules_are_current(receipt: Mapping[str, Any]) -> bool:
    """Expire signals independently of the validated structural baseline."""
    return (not receipt.get("signal_evidence_pending")
            and str(receipt.get("bsp_rules_revision") or "") == BSP_RULES_REVISION
            and receipt.get("bsp_analysis_path") == MT5_L1_ANALYSIS_PATH
            and receipt.get("fractal_signal_revision") == _fractal_signal_revision())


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
    receipt_override: Mapping[str, Any] | None = None,
    allow_legacy_checkpoint: bool = False,
    preloaded_state: Mapping[str, Any] | None = None,
) -> tuple[bool, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Verify the small manifest/state/receipt proof without loading a bundle."""
    manifest = _load_json_object(symbol_dir / f"{stub}_L0_to_L4_manifest.json") or {}
    receipt = dict(receipt_override) if receipt_override is not None else (
        _load_json_object(_publication_receipt_path(symbol_dir, stub)) or {}
    )
    if not manifest or not receipt:
        return False, manifest, {}, receipt
    official_revision = str(manifest.get("revision") or "")
    if not official_revision:
        return False, manifest, {}, receipt
    if str(manifest.get("input_revision") or "") != str(current_input_revision):
        return False, manifest, {}, receipt
    if str(receipt.get("manifest_revision") or "") != official_revision:
        return False, manifest, {}, receipt
    if require_market_input_revision and str(receipt.get("market_input_revision") or "") != str(current_market_input_revision):
        return False, manifest, {}, receipt
    state = preloaded_state if isinstance(preloaded_state, dict) else (
        dict(preloaded_state) if isinstance(preloaded_state, Mapping) else (_load_sidepath_state(symbol_dir, stub) or {})
    )
    if not state:
        return False, manifest, state, receipt
    if manifest.get("output_scope") != state.get("output_scope") or (
        not allow_legacy_checkpoint and state.get("output_scope") != MT5_L2_OUTPUT_SCOPE
    ):
        return False, manifest, state, receipt
    receipt_contract = receipt.get("file_contract_version", PUBLICATION_FILE_CONTRACT_VERSION)
    legacy_contract = (allow_legacy_checkpoint and receipt_contract in (1, 2)
                       and _receipt_is_trusted(receipt))
    if receipt_contract != PUBLICATION_FILE_CONTRACT_VERSION and not legacy_contract:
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
    if not receipt.get("bsp_analysis_path") and _receipt_is_trusted(receipt):
        # Earlier, fully verified receipts can establish the structural
        # baseline for a signal-only refresh. They cannot prove the new chart.
        expected.discard(("mt5", f"{stub}_bsp_chart.json"))
    if receipt.get("fractal_signal_revision"):
        expected.add(("state", f"{stub}_fractal_bsp_state.json"))
    else:
        # Old receipts still prove the unchanged structural baseline. They
        # cannot satisfy _bsp_receipt_rules_are_current, so only a signal
        # refresh may consume this proof and add the new files transactionally.
        expected.discard(("local", f"{stub}_fractal_bsp.json"))
        expected.discard(("mt5", f"{stub}_fractal_bsp.json"))
    if legacy_contract:
        # Pre-nesting receipts cannot bind a display first created by the
        # upcoming publication. Only checkpoint migration accepts its absence;
        # normal cache hits and new receipts still require the current set.
        # If the old receipt DOES list it, the loop below still verifies it.
        expected.discard(("mt5", f"{stub}_live_nesting.json"))
    if receipt.get("bsp_analysis_path") == MT5_L1_ANALYSIS_PATH:
        expected.add(("state", f"{stub}_live_bsp.json"))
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
    if receipt_needs_refresh and receipt_override is None:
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


def classify_formal_initialization_state(
    *,
    symbol_dir: Path,
    mt5_dir: Path,
    stub: str,
    cache_present: bool,
    previous_l2_segments: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Classify initialization using formal publication proof, never cache presence.

    This is deliberately a small-proof check.  It validates the receipt,
    manifest, state, audit manifest and required file bindings without loading
    the large recursive bundle.  The high-level path still performs the full
    pending checkpoint/bundle audit before consuming an existing baseline.
    """
    root = Path(symbol_dir)
    inventory = formal_evidence_inventory(root, str(stub))
    if not inventory["formal_evidence_present"]:
        state = CACHE_ONLY_NO_FORMAL if cache_present else NO_CACHE_NO_FORMAL
        return {"state": state, "valid": True, "issues": [], "inventory": inventory}

    paths = formal_evidence_paths(root, str(stub))
    required = {"state", "manifest", "receipt", "baseline", "audit_manifest"}
    missing = sorted(required - set(inventory["existing"]))
    if missing:
        return {
            "state": DAMAGED_FORMAL_HISTORY,
            "valid": False,
            "issues": [f"missing_{name}" for name in missing],
            "inventory": inventory,
        }
    manifest = _load_json_object(paths["manifest"]) or {}
    receipt = _load_json_object(paths["receipt"]) or {}
    input_revision = str(manifest.get("input_revision") or "")
    market_revision = str(receipt.get("market_input_revision") or "")
    valid, _manifest, _state, _receipt = _cache_proof_is_valid(
        symbol_dir=root,
        mt5_dir=Path(mt5_dir),
        audit_dir=paths["audit_manifest"].parent,
        stub=str(stub),
        current_input_revision=input_revision,
        current_market_input_revision=market_revision,
        receipt_override=receipt,
        allow_legacy_checkpoint=True,
    )
    if not valid and _receipt_is_trusted(receipt):
        # A blocked analysis may update only the three observer journals.
        # Consume their existing hash-bound proof just as checkpoint loading
        # does, while retaining every successful publication/state binding.
        barrier_receipt = _pending_barrier_checkpoint_receipt(root, str(stub), receipt)
        if barrier_receipt is not None:
            valid, _manifest, _state, _receipt = _cache_proof_is_valid(
                symbol_dir=root,
                mt5_dir=Path(mt5_dir),
                audit_dir=paths["audit_manifest"].parent,
                stub=str(stub),
                current_input_revision=input_revision,
                current_market_input_revision=market_revision,
                receipt_override=barrier_receipt,
                allow_legacy_checkpoint=True,
            )
    if not valid or not input_revision:
        return {
            "state": DAMAGED_FORMAL_HISTORY,
            "valid": False,
            "issues": ["formal_publication_proof_invalid"],
            "inventory": inventory,
        }
    state = VALID_FORMAL_BASELINE if list(previous_l2_segments or []) else VALID_FORMAL_NO_L2
    return {"state": state, "valid": True, "issues": [], "inventory": inventory}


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


def _build_sidepath_cache_hit_result(
    *,
    engine: str,
    authoritative: str,
    l0_count: int,
    symbol_dir: Path,
    mt5_dir: Path,
    stub: str,
    official_manifest: Mapping[str, Any],
    current_state: Mapping[str, Any],
    receipt: Mapping[str, Any],
    current_market_input_revision: str,
    state_path: Path,
    incremental_diagnostics: Mapping[str, Any] | None,
    sidepath_stage_timing: Mapping[str, float],
    contract_validation_calls: int,
) -> dict[str, Any]:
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
    loaded_signal = _load_json_object(symbol_dir / f"{stub}_bsp_events.json")
    if loaded_signal is not None:
        signal_payload = loaded_signal
    online_state = _load_json_object(
        symbol_dir / f"{stub}_bsp_online_state.json"
    ) or {}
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
        "counts": _counts_from_manifest(official_manifest, l0_count=l0_count),
        "manifest_path": str(symbol_dir / f"{stub}_L0_to_L4_manifest.json"),
        "quality_gate": _quality_gate(official_manifest),
        "published_paths": existing_paths,
        "signal_status": "cache_hit",
        "signal_failures": {},
        "update_mode": "stable_noop",
        "requires_full_audit": False,
        "current_bundle_source": "publication_receipt",
        "current_bundle": None,
        "incremental_diagnostics": dict(incremental_diagnostics or {}),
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
        "contract_validation_calls": int(contract_validation_calls),
    }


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


_CONTRACT_FAILURE_UNIT_FIELDS = (
    "final_unit_id",
    "final_unit_label",
    "unit_type",
    "direction",
    "segment_indices",
    "boundary_pending_side",
    "boundary_pending_reason",
    "unresolved_reason",
    "is_sure",
    "confirmation_status",
)


def _contract_failure_unit_identity(unit: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    return (
        str(unit.get("unit_type") or ""),
        tuple(str(value) for value in unit.get("segment_indices") or []),
    )


def _compact_contract_failure_unit(unit: Mapping[str, Any]) -> dict[str, Any]:
    """Keep causal partition evidence without copying a full classifier bundle."""

    compact = {
        key: deepcopy(unit.get(key))
        for key in _CONTRACT_FAILURE_UNIT_FIELDS
        if key in unit
    }
    issue_types: set[str] = set()
    for key, value in unit.items():
        if key.startswith("source_") or key.startswith("recursive_projection_block"):
            compact[key] = deepcopy(value)
        if key == "audit_issue_types" or key.endswith("_audit_issue_types") or key.endswith(
            "_projection_block_issue_types"
        ):
            values = value if isinstance(value, (list, tuple, set)) else [value]
            issue_types.update(str(item) for item in values if str(item))
    if issue_types:
        compact["audit_issue_types"] = sorted(issue_types)
    return compact


def _contract_failure_report_units(
    outcome: Mapping[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    report = outcome.get("report")
    entries = report.get("levels") if isinstance(report, Mapping) else None
    units_by_level: dict[str, list[dict[str, Any]]] = {}
    for entry in entries or []:
        if not isinstance(entry, Mapping):
            continue
        level = str(entry.get("level") or "")
        payload = entry.get("payload")
        if level not in SUPPORTED_LEVELS or not isinstance(payload, Mapping):
            continue
        units_by_level[level] = [
            _compact_contract_failure_unit(unit)
            for unit in payload.get("final_units") or []
            if isinstance(unit, Mapping)
        ]
    return units_by_level


def _contract_failure_rule_versions(outcome: Mapping[str, Any]) -> dict[str, str]:
    report = outcome.get("report")
    entries = report.get("levels") if isinstance(report, Mapping) else None
    versions: dict[str, str] = {}
    for entry in entries or []:
        if not isinstance(entry, Mapping):
            continue
        level = str(entry.get("level") or "")
        payload = entry.get("payload")
        if level not in SUPPORTED_LEVELS or not isinstance(payload, Mapping):
            continue
        version = str(payload.get("rule_version") or "")
        if version:
            versions[level] = version
    return versions


def _compact_contract_failure_audit(
    audit: Mapping[str, Any],
    *,
    source: str,
) -> dict[str, Any]:
    rules = audit.get("rules")
    rules = rules if isinstance(rules, Mapping) else {}
    tail3 = rules.get("tail3_window_completion")
    tail3 = tail3 if isinstance(tail3, Mapping) else {}
    contract_checks = tail3.get("contract_checks")
    contract_checks = (
        contract_checks if isinstance(contract_checks, Mapping) else {}
    )
    issue_counts = audit.get("issue_counts")
    issue_counts = issue_counts if isinstance(issue_counts, Mapping) else {}
    return {
        "source": source,
        "contract_checks": deepcopy(dict(contract_checks)),
        "issue_counts": {
            str(key): int(value) for key, value in issue_counts.items()
        },
        "fail_count": int(audit.get("fail_count") or 0),
    }


def _contract_failure_audit_summaries(
    bundle: Mapping[str, Any],
    outcome: Mapping[str, Any],
) -> dict[str, Any]:
    manifest = bundle.get("manifest")
    manifest = manifest if isinstance(manifest, Mapping) else {}
    level_runs = bundle.get("level_runs")
    if not isinstance(level_runs, list):
        level_runs = manifest.get("level_runs")
    formal: dict[str, Any] = {}
    for row in level_runs or []:
        if not isinstance(row, Mapping):
            continue
        level = str(row.get("level") or "")
        audit = row.get("fallback_after")
        if level in SUPPORTED_LEVELS and isinstance(audit, Mapping):
            formal[level] = _compact_contract_failure_audit(
                audit,
                source="bundle.manifest.level_runs[].fallback_after",
            )

    report = outcome.get("report")
    report_levels = report.get("levels") if isinstance(report, Mapping) else None
    diagnostic: dict[str, Any] = {}
    for entry in report_levels or []:
        if not isinstance(entry, Mapping):
            continue
        level = str(entry.get("level") or "")
        payload = entry.get("payload")
        fallback = payload.get("fallback_repair") if isinstance(payload, Mapping) else None
        audit = fallback.get("after_audit") if isinstance(fallback, Mapping) else None
        if level in SUPPORTED_LEVELS and isinstance(audit, Mapping):
            diagnostic[level] = _compact_contract_failure_audit(
                audit,
                source=(
                    "outcome.report.levels[].payload."
                    "fallback_repair.after_audit"
                ),
            )
    return {
        "formal": {
            "source": "formal_delivery",
            "levels": formal,
        },
        "diagnostic": {
            "source": "authoritative_diagnostic_report",
            "levels": diagnostic,
        },
    }


def _contract_failure_lane_diagnostics(
    bundle: Mapping[str, Any],
    outcome: Mapping[str, Any],
) -> dict[str, Any]:
    manifest = bundle.get("manifest")
    coordinate_context = (
        manifest.get("coordinate_context")
        if isinstance(manifest, Mapping)
        else None
    )
    coordinate_context = (
        coordinate_context if isinstance(coordinate_context, Mapping) else {}
    )
    levels = bundle.get("levels")
    levels = levels if isinstance(levels, Mapping) else {}
    watch_by_level = bundle.get("watch_segments_by_level")
    watch_by_level = watch_by_level if isinstance(watch_by_level, Mapping) else {}
    report_units = _contract_failure_report_units(outcome)
    result: dict[str, Any] = {}
    for lane in ("formal", "watch"):
        lane_context = coordinate_context.get(lane)
        lane_levels = (
            lane_context.get("levels")
            if isinstance(lane_context, Mapping)
            else None
        )
        lane_levels = lane_levels if isinstance(lane_levels, Mapping) else {}
        output_levels: dict[str, Any] = {}
        for level in SUPPORTED_LEVELS:
            context_level = lane_levels.get(level)
            context_level = (
                context_level if isinstance(context_level, Mapping) else {}
            )
            level_bundle = levels.get(level)
            level_bundle = level_bundle if isinstance(level_bundle, Mapping) else {}
            if lane == "formal":
                rows = level_bundle.get("segments") or []
            else:
                watch_rows = watch_by_level.get(level)
                if isinstance(watch_rows, list):
                    # An explicit empty watch lane is authoritative.  Falling
                    # back here would silently relabel formal rows as watch.
                    rows = watch_rows
                else:
                    embedded_watch_rows = level_bundle.get("watch_segments")
                    rows = (
                        embedded_watch_rows
                        if isinstance(embedded_watch_rows, list)
                        else []
                    )
            rich_units = report_units.get(level) or []
            rich_by_identity = {
                _contract_failure_unit_identity(unit): unit for unit in rich_units
            }
            final_units: list[dict[str, Any]] = []
            for raw_unit in context_level.get("final_units") or []:
                if not isinstance(raw_unit, Mapping):
                    continue
                compact = _compact_contract_failure_unit(raw_unit)
                rich = rich_by_identity.get(_contract_failure_unit_identity(raw_unit))
                if rich is not None:
                    for key, value in rich.items():
                        compact.setdefault(key, deepcopy(value))
                    compact["detail_source"] = "coordinate_context+authoritative_report"
                else:
                    compact["detail_source"] = "coordinate_context"
                final_units.append(compact)
            output_levels[level] = {
                "source": str(context_level.get("source") or ""),
                "execution_status": str(context_level.get("execution_status") or ""),
                "segment_count": int(context_level.get("segment_count") or len(rows)),
                "segment_revision": str(context_level.get("segment_revision") or ""),
                "source_identity_revision": str(
                    context_level.get("source_identity_revision") or ""
                ),
                "row_indices": [
                    row.get("idx") for row in rows if isinstance(row, Mapping)
                ],
                "classified_segment_indices": list(
                    context_level.get("classified_segment_indices") or []
                ),
                "unclassified_segment_indices": list(
                    context_level.get("unclassified_segment_indices") or []
                ),
                "classified_segment_revision": str(
                    context_level.get("classified_segment_revision") or ""
                ),
                "unclassified_segment_revision": str(
                    context_level.get("unclassified_segment_revision") or ""
                ),
                "final_units": final_units,
            }
        result[lane] = {"levels": output_levels}
    return result


def _contract_failure_diagnostic_payload(
    *,
    bundle: Mapping[str, Any],
    outcome: Mapping[str, Any],
    validation: Mapping[str, Any],
    symbol: str,
    base_level: str,
    stub: str,
    current_input_revision: str,
    current_market_input_revision: str,
    previous_state: Mapping[str, Any] | None,
    next_state: Mapping[str, Any],
    tail_scope_baseline: Mapping[str, Any] | None,
    update_mode: str,
    requires_full_audit: bool,
    initializing_formal_baseline: bool,
    bundle_source: str,
) -> dict[str, Any]:
    manifest = bundle.get("manifest")
    manifest = manifest if isinstance(manifest, Mapping) else {}
    baseline_manifest = (
        tail_scope_baseline.get("manifest")
        if isinstance(tail_scope_baseline, Mapping)
        else None
    )
    baseline_manifest = (
        baseline_manifest if isinstance(baseline_manifest, Mapping) else {}
    )
    coordinate_context = manifest.get("coordinate_context")
    coordinate_context = (
        coordinate_context if isinstance(coordinate_context, Mapping) else {}
    )
    return {
        "schema_version": "mt5_sidepath_contract_failure_diagnostic_v1",
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "stub": str(stub),
        "rule_versions_by_level": _contract_failure_rule_versions(outcome),
        "algorithm_fingerprint": str(
            outcome.get("algorithm_revision")
            or manifest.get("algorithm_revision")
            or ""
        ),
        "current": {
            "input_revision": str(current_input_revision),
            "market_input_revision": str(current_market_input_revision),
            "candidate_manifest_revision": str(manifest.get("revision") or ""),
            "candidate_coordinate_context_revision": str(
                coordinate_context.get("revision") or ""
            ),
            "previous_state_revision": str((previous_state or {}).get("revision") or ""),
            "candidate_state_revision": str(next_state.get("revision") or ""),
            "validation_bundle_revision": str(
                validation.get("bundle_revision") or ""
            ),
            "update_mode": str(update_mode),
            "requires_full_audit": bool(requires_full_audit),
            "initializing_formal_baseline": bool(initializing_formal_baseline),
            "bundle_source": str(bundle_source),
        },
        "baseline": {
            "present": bool(baseline_manifest),
            "manifest_revision": str(baseline_manifest.get("revision") or ""),
            "algorithm_fingerprint": str(
                baseline_manifest.get("algorithm_revision") or ""
            ),
            "input_revision": str(baseline_manifest.get("input_revision") or ""),
            "state_revision": str(baseline_manifest.get("state_revision") or ""),
            "market_input_revision": str(
                baseline_manifest.get("market_input_revision") or ""
            ),
        },
        "validation": {
            "passed": bool(validation.get("passed")),
            "errors": [str(item) for item in validation.get("errors") or []],
            "warnings": [str(item) for item in validation.get("warnings") or []],
        },
        "audit_summaries": _contract_failure_audit_summaries(bundle, outcome),
        "lanes": _contract_failure_lane_diagnostics(bundle, outcome),
    }


def _contract_failure_diagnostic_path(symbol_dir: Path, stub: str) -> Path:
    return (
        Path(symbol_dir)
        / SIDEPATH_FAILURE_DIAGNOSTICS_DIRNAME
        / f"{stub}_sidepath_contract_failure.json"
    )


def _pending_barrier_checkpoint_receipt(symbol_dir: Path, stub: str, receipt: Mapping[str, Any]) -> dict[str, Any] | None:
    """Bind current barrier journals without changing the successful receipt."""
    proof = _load_json_object(symbol_dir / f"{stub}_pending_blocked_barrier_receipt.json") or {}
    if (proof.get("schema_version") != "pending_blocked_observer_proof_v1"
        or str(proof.get("self_revision") or "") != _receipt_self_revision(proof)
        or str(proof.get("publication_receipt_revision") or "") != str(receipt.get("self_revision") or "")
        or str(proof.get("manifest_revision") or "") != str(receipt.get("manifest_revision") or "")
        or str(proof.get("state_revision") or "") != str(receipt.get("state_revision") or "")
        or str(proof.get("generation") or "") != str(receipt.get("generation") or "")):
        return None
    names = {f"{stub}{suffix}.json" for suffix in (
        "_bsp_online_state", "_bsp_macd_early_warning_state", "_bsp_prewatch_state")}
    replacements = {str(row.get("name") or ""): dict(row)
        for row in proof.get("required_observer_files") or [] if isinstance(row, Mapping)}
    if set(replacements) != names or not all(
        row.get("scope") == "state"
        and str(row.get("generation") or "") == str(receipt.get("generation") or "")
        and _stream_sha256(symbol_dir / name)
        == (str(row.get("sha256") or ""), int(row.get("size") or 0))
        for name, row in replacements.items()):
        return None
    verified = deepcopy(dict(receipt))
    verified["required_files"] = [replacements[str(row.get("name"))]
        if row.get("scope") == "state" and str(row.get("name")) in names else dict(row)
        for row in receipt.get("required_files") or []]
    verified["self_revision"] = _receipt_self_revision(verified)
    return verified


def _verify_pending_checkpoint(
    *, symbol_dir: Path, mt5_dir: Path, stub: str,
    previous_state: Mapping[str, Any], baseline_bundle: Mapping[str, Any] | None,
    state_loaded_from_disk: bool = False,
) -> dict[str, Any] | None:
    """Verify the last successful publication before freezing its history."""
    receipt = _load_json_object(_publication_receipt_path(symbol_dir, stub)) or {}
    successful_receipt_revision = str(receipt.get("self_revision") or "")
    if not _receipt_is_trusted(receipt):
        raise RuntimeError("pending_only_publication_receipt_invalid")
    audit_dir = symbol_dir / SIDEPATH_AUDIT_DIRNAME
    checkpoint_manifest = _load_json_object(symbol_dir / f"{stub}_L0_to_L4_manifest.json") or {}
    preloaded = previous_state if state_loaded_from_disk else None
    valid, manifest, disk_state, receipt = _cache_proof_is_valid(
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, audit_dir=audit_dir, stub=stub,
        # The WATCH state can preserve a physical head which is absent from
        # the published formal L0 stream. Each keeps its own input identity.
        current_input_revision=str(checkpoint_manifest.get("input_revision") or ""),
        current_market_input_revision=str(previous_state.get("market_input_revision") or ""),
        allow_legacy_checkpoint=True,
        preloaded_state=preloaded,
    )
    if not valid:
        barrier_receipt = _pending_barrier_checkpoint_receipt(symbol_dir, stub, receipt)
        if barrier_receipt is not None:
            valid, manifest, disk_state, receipt = _cache_proof_is_valid(
                symbol_dir=symbol_dir, mt5_dir=mt5_dir, audit_dir=audit_dir, stub=stub,
                current_input_revision=str(checkpoint_manifest.get("input_revision") or ""),
                current_market_input_revision=str(previous_state.get("market_input_revision") or ""),
                receipt_override=barrier_receipt,
                allow_legacy_checkpoint=True,
                preloaded_state=preloaded,
            )
    if not valid or (
        not (state_loaded_from_disk and previous_state is disk_state)
        and _canonical_revision(previous_state) != _canonical_revision(disk_state)
    ):
        raise RuntimeError("pending_only_latest_checkpoint_file_binding_invalid")
    if (
        str(disk_state.get("revision") or "") != str(receipt.get("state_revision") or "")
        or str(disk_state.get("algorithm_revision") or "") != str(manifest.get("algorithm_revision") or "")
        or not _quality_gate(manifest).get("sidepath_production_ready")
    ):
        raise RuntimeError("pending_only_latest_checkpoint_state_binding_invalid")
    if str(previous_state.get("incremental_scope") or "") == "pending_only":
        return None
    baseline_path = audit_dir / f"{stub}_L0_to_L4_sidepath_full.json"
    entry = next((
        row for row in receipt.get("required_files") or []
        if str(row.get("scope") or "") == "audit" and str(row.get("name") or "") == baseline_path.name
    ), None)
    digest = _stream_sha256(baseline_path)
    if entry is None or digest is None or digest != (str(entry.get("sha256") or ""), int(entry.get("size") or 0)):
        raise RuntimeError("pending_only_full_checkpoint_sha_binding_invalid")
    baseline_manifest = (baseline_bundle or {}).get("manifest") or {}
    if str(baseline_manifest.get("revision") or "") != str(manifest.get("revision") or ""):
        raise RuntimeError("pending_only_full_checkpoint_manifest_binding_invalid")
    return {
        "valid": True,
        "baseline_manifest_revision": str(baseline_manifest["revision"]),
        "baseline_sha256": digest[0],
        "baseline_bundle_revision": _canonical_revision(baseline_bundle),
        "state_revision": str(disk_state["revision"]),
        "receipt_revision": successful_receipt_revision,
    }


def _prepare_rule_change_rebaseline(
    *, symbol_dir: Path, mt5_dir: Path, stub: str,
    previous_state: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Recognize a changed rule only from a verified successful checkpoint."""
    # This policy belongs to the formal ver9/legacy-compatible CMD path.
    # Keep explicit strict/ver8 callers on their existing runtime paths.
    if (str(os.environ.get("CHAN_L0_RULESET") or "ver9").strip().lower() != "ver9"
        or str(os.environ.get("CHAN_L0_ENDPOINT_POLICY") or "legacy_compatible").strip().lower()
        != "legacy_compatible"):
        return None
    if not previous_state:
        return None
    current_algorithm = mt5_sidepath_algorithm_revision()
    current_rule = sidepath_rule_revision(output_scope=MT5_L2_OUTPUT_SCOPE)
    old_algorithm = str(previous_state.get("algorithm_revision") or "")
    old_rule = str(previous_state.get("rule_source_revision") or "")
    scope_changed = previous_state.get("output_scope") != MT5_L2_OUTPUT_SCOPE
    if not scope_changed and (
        old_rule == current_rule or (not old_rule and old_algorithm == current_algorithm)
    ):
        return None
    if not old_algorithm:
        raise RuntimeError("rule_change_rebaseline_previous_revision_missing")
    baseline_path = Path(symbol_dir) / SIDEPATH_AUDIT_DIRNAME / f"{stub}_L0_to_L4_sidepath_full.json"
    # Pending receipts bind the current per-level set, not the retained full
    # audit from an older generation. Only a full checkpoint needs that file
    # for its original receipt verification.
    baseline = (_load_json_object(baseline_path)
        if str(previous_state.get("incremental_scope") or "") != "pending_only" else None)
    _verify_pending_checkpoint(
        symbol_dir=Path(symbol_dir), mt5_dir=Path(mt5_dir), stub=stub,
        previous_state=previous_state, baseline_bundle=baseline,
    )
    receipt = _load_json_object(_publication_receipt_path(Path(symbol_dir), stub)) or {}
    barrier_receipt = _pending_barrier_checkpoint_receipt(Path(symbol_dir), stub, receipt)
    plan = {
        "reason": (
            "output_scope_changed" if scope_changed
            else "rule_source_revision_changed" if old_rule else "legacy_algorithm_revision_changed"
        ),
        "old_algorithm_revision": old_algorithm,
        "new_algorithm_revision": current_algorithm,
        "old_rule_source_revision": old_rule,
        "new_rule_source_revision": current_rule,
        "previous_state_revision": str(previous_state.get("revision") or ""),
        "previous_receipt_revision": str(receipt.get("self_revision") or ""),
        "verified_required_files": deepcopy((barrier_receipt or receipt).get("required_files") or []),
    }
    if barrier_receipt is not None:
        barrier_name = f"{stub}_pending_blocked_barrier_receipt.json"
        digest = _stream_sha256(Path(symbol_dir) / barrier_name)
        if digest is None:
            raise RuntimeError("rule_change_rebaseline_barrier_proof_missing")
        plan["verified_required_files"].append({
            "scope": "state", "name": barrier_name,
            "sha256": digest[0], "size": digest[1],
        })
        plan["verified_barrier_proof"] = barrier_name
    current_bundle = _verified_rule_change_checkpoint_bundle(
        symbol_dir=Path(symbol_dir), stub=stub, plan=plan,
    )
    plan["verified_baseline_manifest_revision"] = str(current_bundle["manifest"]["revision"])
    plan["verified_baseline_bundle_revision"] = _canonical_revision(current_bundle)
    plan["verified_baseline_source"] = "receipt_bound_current_per_level_files"
    return plan


def _verified_rule_change_checkpoint_bundle(
    *, symbol_dir: Path, stub: str, plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Read only the complete current audit set bound by a verified receipt."""
    names = {f"{stub}_{level}{suffix}.json"
        for level in SUPPORTED_LEVELS
        for suffix in ("", "_centers", "_sidepath", "_centers_sidepath")}
    names.update(f"{stub}{suffix}.json" for suffix in (
        "_L0_to_L4_sidepath_manifest", "_L0_to_L4_sidepath_provenance",
        "_L0_to_L4_sidepath_anomalies", "_mt5_display", "_generation"))
    entries = {str(row.get("name") or ""): row
        for row in plan.get("verified_required_files") or [] if row.get("scope") == "audit"}
    audit_dir = Path(symbol_dir) / SIDEPATH_AUDIT_DIRNAME
    for name in sorted(names):
        row = entries.get(name)
        if row is None or _stream_sha256(audit_dir / name) != (
            str(row.get("sha256") or ""), int(row.get("size") or 0)):
            raise RuntimeError(f"rule_change_rebaseline_current_audit_binding_invalid:{name}")
    bundle = _load_current_sidepath_bundle(audit_dir, stub)
    receipt = _load_json_object(_publication_receipt_path(Path(symbol_dir), stub)) or {}
    if (str(receipt.get("self_revision") or "") != str(plan["previous_receipt_revision"])
        or str(bundle["manifest"].get("revision") or "") != str(receipt.get("manifest_revision") or "")
        or (plan.get("verified_baseline_bundle_revision")
            and _canonical_revision(bundle) != plan["verified_baseline_bundle_revision"])):
        raise RuntimeError("rule_change_rebaseline_current_manifest_binding_invalid")
    return bundle


def _verify_rule_change_history_coverage(
    l0_segments: Sequence[Mapping[str, Any]], *,
    previous_state: Mapping[str, Any], baseline_bundle: Mapping[str, Any],
) -> None:
    """A rebaseline must include the latest published WATCH and formal input."""
    from mt5_sync_support.fetch import _parse_dt
    previous_streams = [
        ((baseline_bundle.get("levels") or {}).get("L0") or {}).get("segments") or [],
        (baseline_bundle.get("watch_segments_by_level") or {}).get("L0") or [],
        ((previous_state.get("levels") or {}).get("L0") or {}).get("segments") or [],
        (((previous_state.get("formal_state") or {}).get("levels") or {}).get("L0") or {}).get("segments") or [],
    ]
    rows = list(l0_segments)
    current_start = _parse_dt(rows[0].get("t1")) if rows else None
    current_end = _parse_dt(rows[-1].get("t2")) if rows else None
    for stream in previous_streams:
        if not stream:
            continue
        old_start, old_end = _parse_dt(stream[0].get("t1")), _parse_dt(stream[-1].get("t2"))
        if (current_start is None or current_end is None or old_start is None or old_end is None
            or current_start > old_start or current_end < old_end):
            raise RuntimeError("rule_change_rebaseline_input_does_not_cover_latest_history")


def _archive_rule_change_checkpoint(
    *, symbol_dir: Path, mt5_dir: Path, stub: str, plan: Mapping[str, Any],
) -> Path:
    """Keep the previous proven generation before a new audited publication."""
    old = str(plan["previous_receipt_revision"]).removeprefix("sha256:")
    new = str(plan["new_rule_source_revision"]).removeprefix("sha256:")
    if any(len(value) != 64 or any(c not in "0123456789abcdef" for c in value) for value in (old, new)):
        raise RuntimeError("rule_change_archive_revision_invalid")
    # Keep filenames under the Windows path limit, including long symbol names.
    # Full identities remain in the manifest and prevent truncated-key reuse.
    key = hashlib.sha256(f"{old}:{new}".encode("ascii")).hexdigest()[:20]
    archive = Path(symbol_dir) / "rule_change_archive" / key
    archive_metadata_path = archive / "manifest.json"
    if archive_metadata_path.exists():
        prior = _load_json_object(archive_metadata_path) or {}
        if (str(prior.get("previous_receipt_revision") or "") != str(plan["previous_receipt_revision"])
            or str(prior.get("new_rule_source_revision") or "") != str(plan["new_rule_source_revision"])
            or str(prior.get("revision") or "") != _canonical_revision(
                {name: value for name, value in prior.items() if name != "revision"})):
            raise RuntimeError("rule_change_archive_identity_binding_invalid")
    roots = {"local": Path(symbol_dir), "state": Path(symbol_dir),
             "audit": Path(symbol_dir) / SIDEPATH_AUDIT_DIRNAME, "mt5": Path(mt5_dir)}
    rows = list(plan["verified_required_files"])
    for scope, name in (("local", f"{stub}_L0_to_L4_publication_receipt.json"),):
        if not any(row.get("scope") == scope and row.get("name") == name for row in rows):
            digest = _stream_sha256(roots[scope] / name)
            if digest is None:
                raise RuntimeError("rule_change_archive_source_missing")
            receipt = _load_json_object(roots[scope] / name) or {}
            if (not _receipt_is_trusted(receipt)
                or str(receipt.get("self_revision") or "") != str(plan["previous_receipt_revision"])):
                raise RuntimeError("rule_change_archive_receipt_binding_invalid")
            rows.append({"scope": scope, "name": name, "sha256": digest[0], "size": digest[1]})
    copied = []
    for row in rows:
        scope, name = str(row.get("scope") or ""), str(row.get("name") or "")
        if scope not in roots or not name or Path(name).name != name or "/" in name or "\\" in name:
            raise RuntimeError("rule_change_archive_file_scope_invalid")
        source = roots[scope] / name
        expected = (str(row.get("sha256") or ""), int(row.get("size") or 0))
        if _stream_sha256(source) != expected:
            raise RuntimeError(f"rule_change_archive_source_binding_invalid:{scope}:{name}")
        target = archive / scope / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(source, target)
        if _stream_sha256(target) != expected:
            raise RuntimeError(f"rule_change_archive_copy_binding_invalid:{scope}:{name}")
        copied.append({"scope": scope, "name": name, "sha256": expected[0], "size": expected[1]})
    metadata = {key: value for key, value in plan.items() if key != "verified_required_files"}
    metadata.update(schema_version="rule_change_checkpoint_archive_v1", files=copied)
    metadata["revision"] = _canonical_revision(metadata)
    _atomic_write_json_file(archive_metadata_path, metadata)
    return archive


_UNPUBLISHED_RUNTIME_OUTCOME_SCHEMA = "sidepath_verified_unpublished_runtime_outcome_v1"


def _read_gzip_json_object(path: Path) -> dict[str, Any] | None:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            value = json.load(stream)
    except (OSError, TypeError, ValueError):
        return None
    return dict(value) if isinstance(value, Mapping) else None


def _atomic_write_gzip_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=1) as stream:
        json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
    with temporary.open("r+b") as stream:
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _runtime_snapshot_clock_is_append_safe(
    snapshot: Mapping[str, Any],
    current_snapshot: Mapping[str, Any],
    *,
    base_level: str,
) -> tuple[bool, str]:
    old_klines = [
        dict(row) for row in snapshot.get("closed_klines") or []
        if isinstance(row, Mapping)
    ]
    current_klines = [
        dict(row) for row in current_snapshot.get("closed_klines") or []
        if isinstance(row, Mapping)
    ]
    if len(old_klines) > len(current_klines):
        return False, "runtime_snapshot_market_clock_regressed"
    if old_klines and _canonical_revision(old_klines) != _canonical_revision(
        current_klines[: len(old_klines)]
    ):
        return False, "runtime_snapshot_closed_kline_prefix_changed"
    old_clock = snapshot.get("market_clock")
    old_clock = dict(old_clock) if isinstance(old_clock, Mapping) else {}
    expected_market_revision = canonical_market_input_revision(
        old_klines,
        base_level=base_level,
        rows_are_proven_closed=True,
        proven_closed_revision=str(old_clock.get("closed_merkle_revision") or ""),
    )
    if str(old_clock.get("market_input_revision") or "") != expected_market_revision:
        return False, "runtime_snapshot_market_revision_invalid"
    expected_latest = str((old_klines[-1].get("time") if old_klines else "") or "")
    if str(old_clock.get("latest_closed_time") or "") != expected_latest:
        return False, "runtime_snapshot_market_clock_invalid"
    current_clock = current_snapshot.get("market_clock")
    current_clock = dict(current_clock) if isinstance(current_clock, Mapping) else {}
    if expected_latest and str(current_clock.get("latest_closed_time") or "") < expected_latest:
        return False, "runtime_snapshot_latest_closed_time_regressed"

    old_terminal = snapshot.get("terminal_source")
    current_terminal = current_snapshot.get("terminal_source")
    if old_terminal is not None:
        if not isinstance(old_terminal, Mapping) or not isinstance(current_terminal, Mapping):
            return False, "runtime_snapshot_terminal_source_missing"
        if str(old_terminal.get("schema_version") or "") != str(
            current_terminal.get("schema_version") or ""
        ):
            return False, "runtime_snapshot_terminal_schema_changed"
        old_terminal_clock = str(
            old_terminal.get("as_of_close_time")
            or old_terminal.get("as_of_bar_time")
            or ""
        )
        current_terminal_clock = str(
            current_terminal.get("as_of_close_time")
            or current_terminal.get("as_of_bar_time")
            or ""
        )
        if old_terminal_clock and (
            not current_terminal_clock or current_terminal_clock < old_terminal_clock
        ):
            return False, "runtime_snapshot_terminal_clock_regressed"
    return True, ""


def _runtime_snapshot_time_value(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for candidate in (text, text.replace(".", "-", 2)):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    return None


def _runtime_same_count_live_tail_transition(
    state_validation: Mapping[str, Any],
    previous_snapshot: Mapping[str, Any],
    current_snapshot: Mapping[str, Any],
    *,
    base_level: str,
) -> dict[str, Any] | None:
    """Recognize one recovery-only replay of an extended live L0 tail.

    This does not alter the generic compact-state validator.  It is only a
    bridge between two already verified runtime snapshots, and the caller must
    still execute the normal frozen-pending classifier and all of its audits.
    """
    if bool(state_validation.get("valid")) or str(
        state_validation.get("reason") or ""
    ) != "input_not_append_only":
        return None
    if str(os.environ.get("CHAN_L0_RULESET") or "ver9").strip().lower() != "ver9":
        return None
    if str(
        os.environ.get("CHAN_L0_ENDPOINT_POLICY") or "legacy_compatible"
    ).strip().lower() != "legacy_compatible":
        return None
    if (
        str(os.environ.get("CHAN_INCREMENTAL_SCOPE") or "").strip().lower()
        != "pending_only"
    ):
        return None

    clock_safe, _clock_reason = _runtime_snapshot_clock_is_append_safe(
        previous_snapshot,
        current_snapshot,
        base_level=base_level,
    )
    if not clock_safe:
        return None
    previous_kline_values = previous_snapshot.get("closed_klines")
    current_kline_values = current_snapshot.get("closed_klines")
    if not isinstance(previous_kline_values, (list, tuple)) or not isinstance(
        current_kline_values,
        (list, tuple),
    ):
        return None
    if any(not isinstance(row, Mapping) for row in previous_kline_values) or any(
        not isinstance(row, Mapping) for row in current_kline_values
    ):
        return None
    previous_klines = [dict(row) for row in previous_kline_values]
    current_klines = [dict(row) for row in current_kline_values]
    if len(current_klines) <= len(previous_klines):
        return None
    if previous_klines != current_klines[: len(previous_klines)]:
        return None

    previous_row_values = previous_snapshot.get("l0_segments")
    current_row_values = current_snapshot.get("l0_segments")
    if not isinstance(previous_row_values, (list, tuple)) or not isinstance(
        current_row_values,
        (list, tuple),
    ):
        return None
    if (
        not previous_row_values
        or len(previous_row_values) != len(current_row_values)
        or any(not isinstance(row, Mapping) for row in previous_row_values)
        or any(not isinstance(row, Mapping) for row in current_row_values)
    ):
        return None
    previous_rows = [dict(row) for row in previous_row_values]
    current_rows = [dict(row) for row in current_row_values]
    missing = object()
    for previous_row, current_row in zip(previous_rows, current_rows):
        if previous_row.get("idx", missing) != current_row.get("idx", missing):
            return None
        if previous_row.get(
            "source_root_l0_segment_indices", missing
        ) != current_row.get(
            "source_root_l0_segment_indices", missing
        ):
            return None
    try:
        prefix_matches = _canonical_revision(
            previous_rows[:-1]
        ) == _canonical_revision(current_rows[:-1])
    except (TypeError, ValueError):
        return None
    if not prefix_matches:
        return None

    previous_tail = previous_rows[-1]
    current_tail = current_rows[-1]
    if (
        previous_tail.get("is_sure") is not False
        or current_tail.get("is_sure") is not False
    ):
        return None
    allowed_changes = {"p2", "t2", "high", "low", "end_idx"}
    changed_keys = {
        key
        for key in set(previous_tail) | set(current_tail)
        if previous_tail.get(key, missing) != current_tail.get(key, missing)
    }
    if not changed_keys or changed_keys - allowed_changes:
        return None

    previous_t2 = _runtime_snapshot_time_value(previous_tail.get("t2"))
    current_t2 = _runtime_snapshot_time_value(current_tail.get("t2"))
    if previous_t2 is None or current_t2 is None:
        return None
    try:
        time_advanced = current_t2 > previous_t2
    except TypeError:
        return None
    if not time_advanced:
        return None
    if "end_idx" in changed_keys:
        try:
            previous_end_idx = int(previous_tail["end_idx"])
            current_end_idx = int(current_tail["end_idx"])
        except (KeyError, TypeError, ValueError):
            return None
        if current_end_idx < previous_end_idx:
            return None

    try:
        previous_p2 = float(previous_tail["p2"])
        current_p2 = float(current_tail["p2"])
        previous_high = float(previous_tail["high"])
        current_high = float(current_tail["high"])
        previous_low = float(previous_tail["low"])
        current_low = float(current_tail["low"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(
        math.isfinite(value)
        for value in (
            previous_p2,
            current_p2,
            previous_high,
            current_high,
            previous_low,
            current_low,
        )
    ):
        return None
    direction = str(
        previous_tail.get("direction") or previous_tail.get("dir") or ""
    ).strip().lower()
    if direction == "up":
        if current_p2 < previous_p2:
            return None
    elif direction == "down":
        if current_p2 > previous_p2:
            return None
    else:
        return None
    if current_high < previous_high or current_low > previous_low:
        return None

    return {
        "transition_kind": "same_count_live_tail_replay",
        "requires_recompute": True,
    }


def _comparable_checkpoint_path(value: Path) -> str:
    """Normalize ordinary and extended Windows paths for identity checks."""

    text = os.path.normcase(os.path.normpath(str(value.resolve())))
    if text.casefold().startswith("\\\\?\\UNC\\".casefold()):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _checkpoint_directory_is_bound(directory: Path, expected: Path) -> bool:
    """Require the identity path to remain a direct child of its root."""

    try:
        actual_path = _comparable_checkpoint_path(directory)
        expected_path = _comparable_checkpoint_path(expected)
        root_path = _comparable_checkpoint_path(directory.parent)
        inside_root = (
            actual_path != root_path
            and os.path.commonpath((root_path, actual_path)) == root_path
        )
    except (OSError, TypeError, ValueError):
        return False
    return bool(
        directory.name == expected.name
        and actual_path == expected_path
        and inside_root
    )


def _load_runtime_checkpoint_candidate(
    directory: Path,
    *,
    current_algorithm_revision: str,
    current_snapshot: Mapping[str, Any],
    symbol: str,
    base_level: str,
    stub: str,
    formal_state_revision: str,
    baseline_manifest_revision: str,
    allowed_modes: Sequence[str] = ("incremental",),
    rule_change_checkpoint_revision: str = "",
) -> dict[str, Any] | None:
    if not directory.is_dir() or (directory / "consumed.json").is_file():
        return None
    from chan_recursive_engine.pipeline.search_runtime import (
        _decode,
        _digest,
        checkpoint_directory,
    )

    progress = _read_gzip_json_object(directory / "progress.json.gz")
    if progress is None:
        return None
    identity = str(progress.get("checkpoint_identity") or "")
    try:
        identity_is_canonical = (
            len(identity) == 64
            and bytes.fromhex(identity).hex() == identity
        )
        expected_directory = checkpoint_directory(directory.parent, identity)
        directory_is_bound = (
            identity_is_canonical
            and _checkpoint_directory_is_bound(directory, expected_directory)
        )
    except (OSError, TypeError, ValueError):
        directory_is_bound = False
    if not directory_is_bound:
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    encoded_binding = _read_gzip_json_object(directory / "binding.json.gz")
    if encoded_binding is None:
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    try:
        binding = _decode(encoded_binding)
    except (TypeError, ValueError, ImportError, AttributeError):
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    if not isinstance(binding, Mapping):
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    try:
        binding_identity = _digest(binding)
    except (TypeError, ValueError, KeyError):
        binding_identity = ""
    if binding_identity != identity:
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    progress_status = str(progress.get("search_status") or "")
    if progress_status not in {"running", "incomplete", "completed_unpublished"}:
        return None
    if str(binding.get("algorithm_revision") or "") != str(current_algorithm_revision):
        return None
    if str(binding.get("mode") or "") not in {str(value) for value in allowed_modes}:
        return None
    scope = binding.get("scope")
    scope = dict(scope) if isinstance(scope, Mapping) else {}
    # An empty formal revision is meaningful for an unpublished cold start.
    # Do not replace it with the intermediate parent state revision merely
    # because the value is falsey. Older incremental checkpoints did not carry
    # this explicit field, so only absence permits the compatibility fallback.
    formal_revision = str(
        scope.get("formal_previous_state_revision")
        if "formal_previous_state_revision" in scope
        else scope.get("previous_state_revision")
        or ""
    )
    required_scope = {
        "symbol": str(symbol),
        "base_level": str(base_level),
        "stub": str(stub),
        "incremental_scope": "pending_only",
        "baseline_manifest_revision": str(baseline_manifest_revision),
        "rule_change_checkpoint_revision": str(rule_change_checkpoint_revision),
    }
    if formal_revision != str(formal_state_revision):
        return None
    if any(str(scope.get(key) or "") != value for key, value in required_scope.items()):
        return None
    if progress_status == "running":
        try:
            owner_pid = int(progress.get("owner_pid"))
        except (TypeError, ValueError):
            return {
                "rejected": True,
                "reason": "runtime_snapshot_running_owner_missing",
                "identity": identity,
                "directory": directory,
            }
        if owner_pid != os.getpid():
            from chan_recursive_engine.pipeline.publication_transaction import (
                _process_identity,
            )
            if _process_identity(owner_pid).get("alive") is not False:
                return {
                    "rejected": True,
                    "reason": "runtime_snapshot_owner_still_live",
                    "identity": identity,
                    "directory": directory,
                }

    # Snapshot files are the dominant checkpoint cost.  Read and hash one only
    # after its small binding/progress records prove it can belong to this job.
    encoded_snapshot = _read_gzip_json_object(directory / "input_snapshot.json.gz")
    if encoded_snapshot is None:
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    try:
        snapshot = _decode(encoded_snapshot)
    except (TypeError, ValueError, ImportError, AttributeError):
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    if not isinstance(snapshot, Mapping):
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    try:
        snapshot_identity = _digest(snapshot)
    except (TypeError, ValueError, KeyError):
        snapshot_identity = ""
    if str(binding.get("input_revision") or "") != snapshot_identity:
        return {
            "rejected": True,
            "reason": "runtime_snapshot_checkpoint_binding_invalid",
            "identity": identity,
            "directory": directory,
        }
    rows = snapshot.get("l0_segments")
    if not isinstance(rows, (list, tuple)) or not rows or any(
        not isinstance(row, Mapping) for row in rows
    ):
        return None
    safe, reason = _runtime_snapshot_clock_is_append_safe(
        snapshot,
        current_snapshot,
        base_level=base_level,
    )
    if not safe:
        return {
            "rejected": True,
            "reason": reason,
            "identity": identity,
            "directory": directory,
        }
    clock = snapshot.get("market_clock")
    clock = dict(clock) if isinstance(clock, Mapping) else {}
    return {
        "identity": identity,
        "directory": directory,
        "binding": binding,
        "scope": scope,
        "progress": progress,
        "snapshot": snapshot,
        "latest_closed_time": str(clock.get("latest_closed_time") or ""),
        "parent_identity": str(scope.get("parent_snapshot_identity") or ""),
    }


def _find_pending_runtime_checkpoint(
    checkpoint_root: Path | str | None,
    **kwargs,
) -> dict[str, Any] | None:
    if not checkpoint_root:
        return None
    root = Path(checkpoint_root)
    if not root.is_dir():
        return None
    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for directory in root.iterdir():
        candidate = _load_runtime_checkpoint_candidate(directory, **kwargs)
        if candidate is None:
            continue
        if candidate.get("rejected"):
            rejected.append(candidate)
        else:
            candidates.append(candidate)
    if not candidates:
        if rejected:
            reasons = ",".join(
                sorted({str(row.get("reason") or "unknown") for row in rejected})
            )
            raise RuntimeError(f"pending_runtime_snapshot_rejected:{reasons}")
        return None
    referenced = {
        str(candidate.get("parent_identity") or "")
        for candidate in candidates
        if candidate.get("parent_identity")
    }
    leaves = [candidate for candidate in candidates if candidate["identity"] not in referenced]
    pool = leaves or candidates
    return sorted(
        pool,
        key=lambda row: (str(row.get("latest_closed_time") or ""), str(row["identity"])),
    )[0]


def _validate_unpublished_runtime_outcome(
    outcome: Mapping[str, Any],
    *,
    input_rows: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    algorithm_revision: str,
) -> dict[str, Any]:
    bundle = outcome.get("bundle")
    next_state = outcome.get("next_state")
    if not isinstance(bundle, Mapping) or not isinstance(next_state, Mapping):
        raise RuntimeError("pending_runtime_snapshot_outcome_missing")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    if not bool(validation.get("passed")):
        raise SidepathContractFailure(
            "pending runtime snapshot contract failed: "
            + "; ".join(str(value) for value in validation.get("errors") or [])
        )
    state_validation = validate_same_level_state(
        next_state,
        input_rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
        output_scope=MT5_L2_OUTPUT_SCOPE,
    )
    if not bool(state_validation.get("valid")) or bool(state_validation.get("append_only")):
        raise RuntimeError(
            "pending_runtime_snapshot_state_invalid:"
            + str(state_validation.get("reason") or "not_exact_input")
        )
    return {
        "contract_validation": dict(validation),
        "state_validation": dict(state_validation),
    }


def _write_verified_unpublished_outcome(
    directory: Path,
    *,
    identity: str,
    binding: Mapping[str, Any],
    outcome: Mapping[str, Any],
    validation: Mapping[str, Any],
) -> None:
    core = {
        "schema_version": _UNPUBLISHED_RUNTIME_OUTCOME_SCHEMA,
        "checkpoint_identity": str(identity),
        "binding_revision": _canonical_revision(binding),
        "outcome": dict(outcome),
        "validation": dict(validation),
    }
    payload = {**core, "revision": _canonical_revision(core)}
    _atomic_write_gzip_json(directory / "verified_unpublished.json.gz", payload)


def _load_verified_unpublished_outcome(
    directory: Path,
    *,
    identity: str,
    binding: Mapping[str, Any],
    input_rows: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    algorithm_revision: str,
) -> dict[str, Any]:
    payload = _read_gzip_json_object(directory / "verified_unpublished.json.gz")
    if payload is None:
        raise RuntimeError("pending_runtime_parent_verified_outcome_missing")
    core = {key: value for key, value in payload.items() if key != "revision"}
    if (
        str(payload.get("schema_version") or "") != _UNPUBLISHED_RUNTIME_OUTCOME_SCHEMA
        or str(payload.get("checkpoint_identity") or "") != str(identity)
        or str(payload.get("binding_revision") or "") != _canonical_revision(binding)
        or str(payload.get("revision") or "") != _canonical_revision(core)
    ):
        raise RuntimeError("pending_runtime_parent_verified_outcome_binding_invalid")
    outcome = payload.get("outcome")
    if not isinstance(outcome, Mapping):
        raise RuntimeError("pending_runtime_parent_verified_outcome_invalid")
    _validate_unpublished_runtime_outcome(
        outcome,
        input_rows=input_rows,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
    )
    return dict(outcome)


def _run_sidepath_high_level_unlocked(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    stub: str,
    symbol_dir: Path | str,
    mt5_dir: Path | str,
    mode: object,
    klines: Sequence[Mapping[str, Any]] | None = None,
    terminal_source: Mapping[str, Any] | None = None,
    bsp_expire_minutes: int = 30,
    update_mode: str | None = None,
    force_full: bool = False,
    previous_state: Mapping[str, Any] | None = None,
    kline_snapshot: Any | None = None,
    _closed_klines_proven: bool = False,
    incremental_window_start: str | None = None,
    rule_change_rebaseline: bool = False,
    _search_runtime_options: Mapping[str, Any] | None = None,
    _progress_callback=None,
    _native_history_loader=None,
) -> dict[str, Any]:
    engine = resolve_higher_level_engine(mode)
    authoritative = _authoritative_engine(engine)
    symbol_dir = Path(symbol_dir)
    mt5_dir = Path(mt5_dir)
    sidepath_stage_timing = _new_sidepath_stage_timing()
    runtime_recovery_checkpoint_dirs: list[Path] = []

    def _report_stage(stage: str) -> None:
        if callable(_progress_callback):
            try:
                _progress_callback(
                    'sidepath_' + stage,
                    sidepath_stage_timing=dict(sidepath_stage_timing),
                )
            except Exception:
                # Observability must not change publication or rule decisions.
                pass

    contract_validation_counter = [0]
    effective_force_full = bool(
        force_full
        or str(update_mode or "").lower()
        in {"full", "recovery_full", "forced_full", "forced_full_recompute"}
    )

    state_path = symbol_dir / f"{stub}_L0_to_L4_sidepath_state.json"
    state_loaded_from_disk = not isinstance(previous_state, Mapping)
    previous_state = (
        dict(previous_state)
        if isinstance(previous_state, Mapping)
        else _load_sidepath_state(symbol_dir, stub)
    )
    rule_change_plan = _prepare_rule_change_rebaseline(
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, stub=stub,
        previous_state=previous_state,
    ) if authoritative else None
    if rule_change_rebaseline and rule_change_plan is None:
        raise RuntimeError("rule_change_rebaseline_changed_verified_checkpoint_required")
    rule_change_rebaseline = rule_change_plan is not None
    if rule_change_rebaseline and (not effective_force_full or incremental_window_start is not None):
        raise RuntimeError("rule_change_rebaseline_requires_full_history_input")
    tail_scope_enabled = bool(
        str(os.environ.get("CHAN_L0_RULESET") or "ver9").strip().lower() == "ver9"
        and str(
            os.environ.get("CHAN_L0_ENDPOINT_POLICY") or "legacy_compatible"
        ).strip().lower()
        == "legacy_compatible"
    )
    from chan_recursive_engine._release import R4F_ENABLED
    from chan_recursive_engine.pipeline.frozen_pending_incremental import PENDING_ONLY_POLICY
    is_existing_pending_only = bool(
        not rule_change_rebaseline
        and not effective_force_full
        and os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only"
        and previous_state is not None
        and str(previous_state.get("incremental_scope") or "") == "pending_only"
        and str(previous_state.get("processing_policy") or "") == (
            PENDING_ONLY_POLICY if R4F_ENABLED else "frozen_completed_pending_only_v1"
        )
    )
    tail_scope_baseline = None
    initializing_formal_baseline = False
    if tail_scope_enabled and not is_existing_pending_only:
        tail_scope_baseline_path = (
            symbol_dir
            / SIDEPATH_AUDIT_DIRNAME
            / f"{stub}_L0_to_L4_sidepath_full.json"
        )
        tail_scope_baseline = (
            _verified_rule_change_checkpoint_bundle(symbol_dir=symbol_dir, stub=stub, plan=rule_change_plan)
            if rule_change_rebaseline else _load_json_object(tail_scope_baseline_path)
        )
        if tail_scope_baseline is None:
            # A first full run has no historical cuts to retain. Build its
            # baseline from the current input, then use the same full audit
            # and publication transaction as any other full computation.
            # Missing/corrupt evidence of an existing formal run must still
            # fail closed; forcing a full run cannot erase that distinction.
            summary = _load_json_object(symbol_dir / f"{stub}_cache_summary.json") or {}
            initialization = classify_formal_initialization_state(
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                stub=stub,
                cache_present=bool(int(summary.get("total_rows") or 0)),
                previous_l2_segments=[],
            )
            has_formal_history = initialization["state"] not in {
                NO_CACHE_NO_FORMAL,
                CACHE_ONLY_NO_FORMAL,
            }
            initializing_formal_baseline = bool(
                effective_force_full
                and not tail_scope_baseline_path.exists()
                and not has_formal_history
            )
            if not initializing_formal_baseline:
                if initialization["state"] == DAMAGED_FORMAL_HISTORY:
                    issues = ",".join(initialization.get("issues") or ["unknown"])
                    error = RuntimeError(f"damaged_formal_history_recovery_forbidden:{issues}")
                    error.failure_class = "corrupt_formal_state"
                    error.initialization = initialization
                    raise error
                raise RuntimeError(
                    "V26 runtime requires a readable frozen formal baseline: "
                    f"{tail_scope_baseline_path}"
                )

    if rule_change_rebaseline:
        _verify_rule_change_history_coverage(
            l0_segments, previous_state=previous_state, baseline_bundle=tail_scope_baseline,
        )

    frozen_baseline_proof = None
    pending_checkpoint_verified = False
    if os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only" and previous_state is not None:
        frozen_baseline_proof = _verify_pending_checkpoint(
            symbol_dir=symbol_dir, mt5_dir=mt5_dir, stub=stub,
            previous_state=previous_state, baseline_bundle=tail_scope_baseline,
            state_loaded_from_disk=state_loaded_from_disk,
        )
        # A state already migrated to pending_only intentionally needs no
        # first-migration proof, but the function above still verified its
        # receipt, manifest, state and required file bindings. Keep that fact
        # separate from the optional migration payload.
        pending_checkpoint_verified = True
    current_algorithm_revision = mt5_sidepath_algorithm_revision()
    expected_algorithm_revision = str(
        os.environ.get("CHAN_EXPECTED_ALGORITHM_REVISION") or ""
    )
    if (
        expected_algorithm_revision
        and expected_algorithm_revision != current_algorithm_revision
    ):
        raise RuntimeError(
            "sidepath source revision does not match launcher preflight: "
            f"expected {expected_algorithm_revision}, loaded "
            f"{current_algorithm_revision}"
        )
    _report_stage("market_revision")
    market_started = time.perf_counter()
    current_input_revision = canonical_input_revision(l0_segments)
    current_market_input_revision = canonical_market_input_revision(
        klines,
        base_level=base_level,
        rows_are_proven_closed=True,
        proven_closed_revision=str(
            getattr(
                getattr(kline_snapshot, "proof", None),
                "closed_merkle_revision",
                "",
            )
            or ""
        ),
    )
    _record_sidepath_stage(sidepath_stage_timing, "market_revision", market_started)
    audit_dir = symbol_dir / SIDEPATH_AUDIT_DIRNAME
    prior_audit_manifest = _load_json_object(
        audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json"
    ) or {}
    signal_refresh_state: dict[str, Any] | None = None

    pending_only_noop_checked = False
    if (
        not effective_force_full
        and os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only"
        and str((previous_state or {}).get("incremental_scope") or "") == "pending_only"
    ):
        pending_only_noop_checked = True
        proof_valid, official_manifest, current_state, receipt = _cache_proof_is_valid(
            symbol_dir=symbol_dir, mt5_dir=mt5_dir, audit_dir=audit_dir, stub=stub,
            current_input_revision=current_input_revision,
            current_market_input_revision=current_market_input_revision,
            preloaded_state=previous_state if state_loaded_from_disk else None,
        )
        if (
            proof_valid
            and _bsp_receipt_rules_are_current(receipt)
            and str(current_state.get("algorithm_revision") or "") == current_algorithm_revision
            and str(official_manifest.get("algorithm_revision") or "") == current_algorithm_revision
            and str(current_state.get("revision") or "") == str(receipt.get("state_revision") or "")
        ):
            return _build_sidepath_cache_hit_result(
                engine=engine, authoritative=authoritative, l0_count=len(l0_segments),
                symbol_dir=symbol_dir, mt5_dir=mt5_dir, stub=stub,
                official_manifest=official_manifest, current_state=current_state, receipt=receipt,
                current_market_input_revision=current_market_input_revision, state_path=state_path,
                incremental_diagnostics={
                    "reason": "pending_only_verified_stable_noop", "scope": "pending_only",
                    "global_frontier_input_count": 0, "tail_repair_input_count": 0,
                },
                sidepath_stage_timing=sidepath_stage_timing,
                contract_validation_calls=contract_validation_counter[0],
            )
        if (proof_valid and not _bsp_receipt_rules_are_current(receipt)
                and str(current_state.get("algorithm_revision") or "") == current_algorithm_revision
                and str(official_manifest.get("algorithm_revision") or "") == current_algorithm_revision
                and str(current_state.get("revision") or "") == str(receipt.get("state_revision") or "")):
            signal_refresh_state = deepcopy(current_state)

    # A caller-requested full recompute remains authoritative.  Otherwise a
    # byte-proven current publication may return before V9's mandatory full
    # classifier replay, but only after the retained formal baseline and the
    # complete state/manifest/receipt/file proof independently pass.
    if (
        not effective_force_full
        and not pending_only_noop_checked
        and tail_scope_enabled
        and isinstance(tail_scope_baseline, Mapping)
    ):
        proof_valid, official_manifest, current_state, receipt = (
            _cache_proof_is_valid(
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                audit_dir=audit_dir,
                stub=stub,
                current_input_revision=current_input_revision,
                current_market_input_revision=current_market_input_revision,
            )
        )
        state_validation = validate_same_level_state(
            current_state,
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=current_algorithm_revision,
            output_scope=MT5_L2_OUTPUT_SCOPE,
        )
        baseline_manifest = tail_scope_baseline.get("manifest")
        baseline_manifest = (
            baseline_manifest if isinstance(baseline_manifest, Mapping) else {}
        )
        baseline_revision = str(baseline_manifest.get("revision") or "")
        baseline_validation: Mapping[str, Any] = {"passed": False}
        baseline_proof_ready = bool(
            proof_valid
            and bool(state_validation.get("valid"))
            and state_validation.get("append_only") is False
            and str(official_manifest.get("algorithm_revision") or "")
            == current_algorithm_revision
            and str(baseline_manifest.get("algorithm_revision") or "")
            == current_algorithm_revision
            and baseline_revision
            and _baseline_manifest_revision(official_manifest) == baseline_revision
        )
        if baseline_proof_ready:
            _report_stage("baseline_contract_validation")
            baseline_validation_started = time.perf_counter()
            contract_validation_counter[0] += 1
            baseline_validation = validate_l0_to_l4_sidepath_bundle(
                tail_scope_baseline
            )
            _record_sidepath_stage(
                sidepath_stage_timing,
                "contract_validation",
                baseline_validation_started,
            )
        if baseline_validation.get("passed") and _bsp_receipt_rules_are_current(receipt):
            return _build_sidepath_cache_hit_result(
                engine=engine,
                authoritative=authoritative,
                l0_count=len(l0_segments),
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                stub=stub,
                official_manifest=official_manifest,
                current_state=current_state,
                receipt=receipt,
                current_market_input_revision=current_market_input_revision,
                state_path=state_path,
                incremental_diagnostics={
                    "reason": "pre_authoritative_stable_noop",
                    "state_validation": dict(state_validation),
                    "baseline_manifest_revision": baseline_revision,
                    "global_frontier_input_count": 0,
                    "tail_repair_input_count": 0,
                },
                sidepath_stage_timing=sidepath_stage_timing,
                contract_validation_calls=contract_validation_counter[0],
            )
        if (bool(baseline_validation.get("passed"))
                and not _bsp_receipt_rules_are_current(receipt)
                and (os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() != "pending_only"
                     or str(current_state.get("incremental_scope") or "") == "pending_only")):
            signal_refresh_state = deepcopy(current_state)
    _report_stage("authoritative_outcome")
    authoritative_started = time.perf_counter()
    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization, use_rule_change_rebaseline
    frontier_wait_path = symbol_dir / SIDEPATH_FAILURE_DIAGNOSTICS_DIRNAME / f"{stub}_market_frontier_wait.json"
    waiting_state_path = symbol_dir / SIDEPATH_FAILURE_DIAGNOSTICS_DIRNAME / f"{stub}_market_frontier_wait_state.json"
    waiting_checkpoint_paths = (state_path, symbol_dir / f"{stub}_L0_to_L4_publication_receipt.json")
    frontier_wait_binding = None
    if pending_checkpoint_verified and signal_refresh_state is None and not _search_runtime_options:
        frontier_wait_binding = {
            "algorithm_revision": current_algorithm_revision,
            "previous_state_revision": str(previous_state.get("revision") or ""),
            "physical_l0_revision": current_input_revision,
            "incremental_window_start": str(incremental_window_start or ""),
            "force_full": effective_force_full,
            "rule_change_rebaseline": rule_change_rebaseline,
            # A blocked full replay can still refresh the observer journals
            # when closed bars advance without changing the physical L0.
            "market_input_revision": current_market_input_revision if rule_change_rebaseline else "",
        }
        last_wait = _load_json_object(frontier_wait_path) or {}
        verified_wait = load_waiting(
            binding=frontier_wait_binding, previous_state=previous_state,
            checkpoint_verified=pending_checkpoint_verified,
            checkpoint_paths=waiting_checkpoint_paths, checkpoint_path=waiting_state_path,
            market_revision=current_market_input_revision,
        )
        if verified_wait is not None:
            raise verified_wait
        if (
            last_wait.get("binding") == frontier_wait_binding
            and classify_failure(
                last_wait.get("error") or "",
                exception_type=str(last_wait.get("exception_type") or ""),
            ) == MARKET_FRONTIER_BLOCKED
            # Old string-only observations need one real classifier rejection
            # before they can become a source-bound operational waiting state.
            and not str(last_wait.get("error") or "").startswith(
                "pending_only_stitch_validation_failed:"
            )
        ):
            error_type = (
                SidepathContractFailure
                if last_wait.get("exception_type") == "SidepathContractFailure"
                else RuntimeError
            )
            error = error_type(str(last_wait["error"]))
            error.failure_class = MARKET_FRONTIER_BLOCKED
            error.stage = "market_frontier_unchanged_input"
            raise error

    def _remember_frontier_wait(error: RuntimeError) -> None:
        if frontier_wait_binding is None or classify_failure(
            error, exception_type=type(error).__name__,
            explicit_class=str(getattr(error, "failure_class", "") or ""),
        ) != MARKET_FRONTIER_BLOCKED:
            return
        try:
            _atomic_write_json_file(frontier_wait_path, {
                "binding": frontier_wait_binding,
                "exception_type": type(error).__name__,
                "error": str(error),
            })
        except OSError as exc:
            error.add_note(f"could not persist market frontier wait: {exc}")

    if signal_refresh_state is not None:
        # The complete publication proof already binds unchanged structure.
        # Expiring only BSP rules must not invoke V31's full classifier replay.
        # The current compact bundle still passes the normal contract below.
        outcome = {
            "bundle": _load_bundle(symbol_dir, stub),
            "next_state": signal_refresh_state,
            "update_mode": "stable_noop",
            "requires_full_audit": False,
            "diagnostics": {"reason": "bsp_rules_revision_refresh"},
        }
    else:
        def _compute_authoritative(
            rows,
            *,
            state,
            full,
            baseline,
            window_start,
            baseline_proof,
            unpublished_proof=None,
            unpublished_input_rows=None,
        ):
            try:
                return _authoritative_same_level_outcome(
                    rows,
                    symbol=symbol,
                    base_level=base_level,
                    previous_state=state,
                    force_full=full,
                    tail_scope_baseline=baseline,
                    incremental_window_start=window_start,
                    frozen_baseline_proof=baseline_proof,
                    unpublished_baseline_proof=unpublished_proof,
                    unpublished_baseline_input_rows=unpublished_input_rows,
                )
            except RuntimeError as exc:
                if rows is l0_segments and state is previous_state:
                    _remember_frontier_wait(exc)
                    if frontier_wait_binding is not None:
                        waiting = create_waiting(
                            exc, binding=frontier_wait_binding, previous_state=previous_state,
                            checkpoint_verified=pending_checkpoint_verified,
                            checkpoint_paths=waiting_checkpoint_paths, checkpoint_path=waiting_state_path,
                            market_revision=current_market_input_revision,
                        )
                        if waiting is not None:
                            raise waiting from exc
                raise

        with use_cold_full_initialization(enabled=initializing_formal_baseline), use_rule_change_rebaseline(enabled=rule_change_rebaseline):
            runtime_options = dict(_search_runtime_options or {})
            if not runtime_options:
                outcome = _compute_authoritative(
                    l0_segments,
                    state=previous_state,
                    full=effective_force_full,
                    baseline=tail_scope_baseline,
                    window_start=incremental_window_start,
                    baseline_proof=frozen_baseline_proof,
                )
            else:
                from chan_recursive_engine.pipeline.search_runtime import (
                    RuntimeBudgetIncomplete,
                    use_search_runtime,
                )

                search_mode = (
                    "rebaseline" if rule_change_rebaseline
                    else "cold_full" if effective_force_full or initializing_formal_baseline
                    else "incremental"
                )
                raw_mode_budgets = runtime_options.get("mode_budgets_seconds")
                mode_budgets = dict(raw_mode_budgets) if isinstance(raw_mode_budgets, Mapping) else {}

                def _limit(value):
                    try:
                        parsed = float(value)
                    except (TypeError, ValueError):
                        return None
                    return parsed if parsed >= 0.0 else None

                limits = [
                    value for value in (
                        _limit(runtime_options.get("total_timeout_seconds")),
                        _limit(mode_budgets.get(search_mode)),
                    ) if value is not None
                ]
                job_timeout = _limit(runtime_options.get("job_analysis_timeout_seconds"))
                analysis_elapsed = _limit(runtime_options.get("analysis_elapsed_seconds"))
                job_started = _limit(runtime_options.get("job_started_monotonic"))
                reserve = _limit(runtime_options.get("postprocess_reserve_seconds")) or 0.0
                if job_timeout is not None and analysis_elapsed is not None:
                    limits.append(max(0.0, job_timeout - analysis_elapsed - reserve))
                elif job_timeout is not None and job_started is not None:
                    # Backward-compatible fallback for older launchers. New
                    # callers pass analysis_elapsed_seconds so broker-fetch
                    # wall time is not charged twice against analysis.
                    limits.append(max(0.0, job_timeout - (time.monotonic() - job_started) - reserve))
                if not limits:
                    raise ValueError("sidepath_search_budget_missing")
                budget_seconds = min(limits)
                checkpoint_root = runtime_options.get("checkpoint_root")
                if budget_seconds <= 0.0:
                    raise RuntimeBudgetIncomplete(
                        "search_runtime_before_start",
                        "",
                        reason="job_budget_exhausted",
                    )

                # The search and checkpoint identity consume the same pinned
                # snapshot. A newer input cannot replay unfinished old work.
                pinned_rows = tuple(deepcopy(dict(row)) for row in l0_segments)
                pinned_klines = tuple(
                    deepcopy(dict(row)) for row in (klines or [])
                    if isinstance(row, Mapping)
                )
                pinned_terminal_source = (
                    deepcopy(dict(terminal_source))
                    if isinstance(terminal_source, Mapping)
                    else None
                )
                search_input_snapshot = {
                    "l0_segments": pinned_rows,
                    "closed_klines": pinned_klines,
                    "terminal_source": pinned_terminal_source,
                    "market_clock": {
                        "market_input_revision": current_market_input_revision,
                        "latest_closed_time": str(
                            (pinned_klines[-1].get("time") if pinned_klines else "") or ""
                        ),
                        "closed_merkle_revision": str(
                            getattr(
                                getattr(kline_snapshot, "proof", None),
                                "closed_merkle_revision",
                                "",
                            ) or ""
                        ),
                    },
                }
                baseline_manifest = (
                    dict(tail_scope_baseline.get("manifest") or {})
                    if isinstance(tail_scope_baseline, Mapping)
                    else {}
                )
                rule_change_checkpoint_revision = (
                    _canonical_revision(rule_change_plan)
                    if isinstance(rule_change_plan, Mapping)
                    else ""
                )
                scope_binding = {
                    "symbol": str(symbol),
                    "base_level": str(base_level),
                    "stub": str(stub),
                    "incremental_scope": str(os.environ.get("CHAN_INCREMENTAL_SCOPE") or ""),
                    "output_scope": MT5_L2_OUTPUT_SCOPE,
                    "incremental_window_start": str(incremental_window_start or ""),
                    "previous_state_revision": str((previous_state or {}).get("revision") or ""),
                    "baseline_manifest_revision": str(baseline_manifest.get("revision") or ""),
                    "rule_change_checkpoint_revision": rule_change_checkpoint_revision,
                }

                def _search_observer(event):
                    if callable(_progress_callback):
                        try:
                            _progress_callback("sidepath_search_runtime", search_runtime=dict(event))
                        except Exception:
                            pass

                budget_started = time.monotonic()

                def _remaining_budget() -> float:
                    return max(0.0, budget_seconds - (time.monotonic() - budget_started))

                def _unpublished_formal_identity() -> dict[str, Any]:
                    if search_mode == "cold_full":
                        return {
                            "kind": "cold_full_no_formal",
                            "baseline_manifest_revision": "",
                        }
                    if search_mode == "rebaseline":
                        return {
                            "kind": "rule_change_rebaseline",
                            "baseline_manifest_revision": str(
                                (rule_change_plan or {}).get(
                                    "verified_baseline_manifest_revision"
                                )
                                or ""
                            ),
                            "receipt_revision": str(
                                (rule_change_plan or {}).get(
                                    "previous_receipt_revision"
                                )
                                or ""
                            ),
                        }
                    raise RuntimeError("pending_runtime_unpublished_root_mode_invalid")

                def _load_completed_unpublished_chain(
                    candidate: Mapping[str, Any],
                    *,
                    seen: frozenset[str] = frozenset(),
                ) -> tuple[
                    dict[str, Any],
                    tuple[dict[str, Any], ...],
                    Any,
                    list[str],
                ]:
                    """Rebuild live proof authority from a verified parent chain."""
                    from chan_recursive_engine.pipeline.frozen_pending_incremental import (
                        prepare_unpublished_baseline,
                    )
                    from chan_recursive_engine.pipeline.search_runtime import (
                        checkpoint_directory,
                    )

                    identity = str(candidate.get("identity") or "")
                    if not identity or identity in seen:
                        raise RuntimeError("pending_runtime_parent_checkpoint_cycle")
                    rows = tuple(
                        deepcopy(dict(row))
                        for row in (candidate.get("snapshot") or {}).get(
                            "l0_segments"
                        )
                        or []
                    )
                    if not rows:
                        raise RuntimeError("pending_runtime_parent_input_missing")
                    outcome = _load_verified_unpublished_outcome(
                        Path(candidate["directory"]),
                        identity=identity,
                        binding=candidate["binding"],
                        input_rows=rows,
                        symbol=symbol,
                        base_level=base_level,
                        algorithm_revision=current_algorithm_revision,
                    )
                    state = outcome.get("next_state")
                    if not isinstance(state, Mapping):
                        raise RuntimeError("pending_runtime_parent_state_missing")
                    parent_identity = str(candidate.get("parent_identity") or "")
                    mode = str((candidate.get("binding") or {}).get("mode") or "")
                    if not parent_identity:
                        if mode not in {"cold_full", "rebaseline"}:
                            raise RuntimeError("pending_runtime_unpublished_root_mode_invalid")
                        proof = prepare_unpublished_baseline(
                            outcome,
                            rows,
                            symbol=symbol,
                            base_level=base_level,
                            algorithm_revision=current_algorithm_revision,
                            mode=mode,
                            scope_binding=candidate["scope"],
                            formal_baseline_identity=_unpublished_formal_identity(),
                        )
                        return dict(outcome), rows, proof, [identity]

                    parent_directory = checkpoint_directory(
                        checkpoint_root,
                        parent_identity,
                    )
                    parent_candidate = _load_runtime_checkpoint_candidate(
                        parent_directory,
                        current_algorithm_revision=current_algorithm_revision,
                        current_snapshot=search_input_snapshot,
                        symbol=symbol,
                        base_level=base_level,
                        stub=stub,
                        formal_state_revision=str(
                            (previous_state or {}).get("revision") or ""
                        ),
                        baseline_manifest_revision=str(
                            baseline_manifest.get("revision") or ""
                        ),
                        allowed_modes=("cold_full", "rebaseline", "incremental"),
                        rule_change_checkpoint_revision=rule_change_checkpoint_revision,
                    )
                    if not parent_candidate or parent_candidate.get("rejected"):
                        raise RuntimeError("pending_runtime_parent_checkpoint_invalid")
                    (
                        parent_outcome,
                        parent_rows,
                        parent_proof,
                        chain,
                    ) = _load_completed_unpublished_chain(
                        parent_candidate,
                        seen=seen | {identity},
                    )
                    parent_state = parent_outcome.get("next_state")
                    if not isinstance(parent_state, Mapping) or str(
                        parent_state.get("revision") or ""
                    ) != str(
                        (candidate.get("scope") or {}).get(
                            "intermediate_state_revision"
                        )
                        or ""
                    ):
                        raise RuntimeError("pending_runtime_parent_state_binding_invalid")
                    append_validation = validate_same_level_state(
                        parent_state,
                        rows,
                        symbol=symbol,
                        base_level=base_level,
                        algorithm_revision=current_algorithm_revision,
                        output_scope=MT5_L2_OUTPUT_SCOPE,
                    )
                    parent_transition = _runtime_same_count_live_tail_transition(
                        append_validation,
                        parent_candidate["snapshot"],
                        candidate["snapshot"],
                        base_level=base_level,
                    )
                    if not (
                        (
                            bool(append_validation.get("valid"))
                            and bool(append_validation.get("append_only"))
                        )
                        or bool(
                            (parent_transition or {}).get("requires_recompute")
                        )
                    ):
                        raise RuntimeError(
                            "pending_runtime_parent_source_chain_invalid:"
                            + str(append_validation.get("reason") or "not_append_only")
                        )
                    proof = prepare_unpublished_baseline(
                        outcome,
                        rows,
                        symbol=symbol,
                        base_level=base_level,
                        algorithm_revision=current_algorithm_revision,
                        mode="incremental",
                        scope_binding=candidate["scope"],
                        formal_baseline_identity=_unpublished_formal_identity(),
                        parent_proof=parent_proof,
                    )
                    return dict(outcome), rows, proof, [*chain, identity]

                pending_checkpoint = None
                pending_snapshot_eligible = bool(
                    (
                        search_mode == "incremental"
                        and isinstance(previous_state, Mapping)
                        and isinstance(tail_scope_baseline, Mapping)
                        and pending_checkpoint_verified
                    )
                    or (search_mode == "cold_full" and initializing_formal_baseline)
                    or (
                        search_mode == "rebaseline"
                        and isinstance(previous_state, Mapping)
                        and isinstance(tail_scope_baseline, Mapping)
                        and isinstance(rule_change_plan, Mapping)
                    )
                )
                if pending_snapshot_eligible:
                    pending_checkpoint = _find_pending_runtime_checkpoint(
                        checkpoint_root,
                        current_algorithm_revision=current_algorithm_revision,
                        current_snapshot=search_input_snapshot,
                        symbol=symbol,
                        base_level=base_level,
                        stub=stub,
                        formal_state_revision=str((previous_state or {}).get("revision") or ""),
                        baseline_manifest_revision=str(baseline_manifest.get("revision") or ""),
                        allowed_modes=tuple(dict.fromkeys((search_mode, "incremental"))),
                        rule_change_checkpoint_revision=rule_change_checkpoint_revision,
                    )

                recovery_chain: list[str] = []
                if pending_checkpoint is not None:
                    candidate_snapshot = dict(pending_checkpoint["snapshot"])
                    candidate_rows = tuple(
                        deepcopy(dict(row))
                        for row in candidate_snapshot.get("l0_segments") or []
                    )
                    candidate_scope = dict(pending_checkpoint["scope"])
                    candidate_mode = str(
                        pending_checkpoint["binding"].get("mode") or ""
                    )
                    candidate_state: Mapping[str, Any] | None = previous_state
                    candidate_baseline = tail_scope_baseline
                    candidate_unpublished_proof = None
                    candidate_unpublished_rows = None
                    parent_identity = str(pending_checkpoint.get("parent_identity") or "")
                    if parent_identity:
                        from chan_recursive_engine.pipeline.search_runtime import checkpoint_directory
                        parent_directory = checkpoint_directory(checkpoint_root, parent_identity)
                        parent_candidate = _load_runtime_checkpoint_candidate(
                            parent_directory,
                            current_algorithm_revision=current_algorithm_revision,
                            current_snapshot=search_input_snapshot,
                            symbol=symbol,
                            base_level=base_level,
                            stub=stub,
                            formal_state_revision=str((previous_state or {}).get("revision") or ""),
                            baseline_manifest_revision=str(baseline_manifest.get("revision") or ""),
                            allowed_modes=("cold_full", "rebaseline", "incremental"),
                            rule_change_checkpoint_revision=rule_change_checkpoint_revision,
                        )
                        if not parent_candidate or parent_candidate.get("rejected"):
                            raise RuntimeError("pending_runtime_parent_checkpoint_invalid")
                        if search_mode in {"cold_full", "rebaseline"}:
                            (
                                parent_outcome,
                                parent_rows,
                                candidate_unpublished_proof,
                                parent_chain,
                            ) = _load_completed_unpublished_chain(parent_candidate)
                            candidate_baseline = parent_outcome["bundle"]
                            candidate_unpublished_rows = parent_rows
                            recovery_chain.extend(parent_chain)
                            runtime_recovery_checkpoint_dirs.extend(
                                Path(checkpoint_directory(checkpoint_root, identity))
                                for identity in parent_chain
                            )
                        else:
                            parent_rows = tuple(
                                deepcopy(dict(row))
                                for row in parent_candidate["snapshot"].get(
                                    "l0_segments"
                                )
                                or []
                            )
                            parent_outcome = _load_verified_unpublished_outcome(
                                parent_directory,
                                identity=parent_identity,
                                binding=parent_candidate["binding"],
                                input_rows=parent_rows,
                                symbol=symbol,
                                base_level=base_level,
                                algorithm_revision=current_algorithm_revision,
                            )
                            recovery_chain.append(parent_identity)
                        parent_state = parent_outcome.get("next_state")
                        if not isinstance(parent_state, Mapping) or str(
                            parent_state.get("revision") or ""
                        ) != str(candidate_scope.get("intermediate_state_revision") or ""):
                            raise RuntimeError("pending_runtime_parent_state_binding_invalid")
                        candidate_state = parent_state
                        if (
                            search_mode == "incremental"
                            and parent_state.get("unpublished_baseline_binding")
                        ):
                            candidate_baseline = None

                    candidate_budget = _remaining_budget()
                    if candidate_budget <= 0.0:
                        raise RuntimeBudgetIncomplete(
                            "pending_runtime_snapshot_before_resume",
                            str(pending_checkpoint["directory"]),
                            reason="job_budget_exhausted",
                        )
                    with use_cold_full_initialization(
                        enabled=candidate_mode == "cold_full"
                    ), use_rule_change_rebaseline(
                        enabled=candidate_mode == "rebaseline"
                    ):
                        with use_search_runtime(
                            input_rows=candidate_snapshot,
                            algorithm_revision=current_algorithm_revision,
                            mode=candidate_mode,
                            scope_binding=candidate_scope,
                            budget_seconds=candidate_budget,
                            checkpoint_root=checkpoint_root,
                            observer=_search_observer,
                        ) as candidate_runtime:
                            candidate_outcome = _compute_authoritative(
                                candidate_rows,
                                state=candidate_state,
                                full=candidate_mode in {"cold_full", "rebaseline"},
                                baseline=candidate_baseline,
                                window_start=str(
                                    candidate_scope.get("incremental_window_start") or ""
                                ) or None,
                                baseline_proof=frozen_baseline_proof,
                                unpublished_proof=candidate_unpublished_proof,
                                unpublished_input_rows=candidate_unpublished_rows,
                            )
                    candidate_validation = _validate_unpublished_runtime_outcome(
                        candidate_outcome,
                        input_rows=candidate_rows,
                        symbol=symbol,
                        base_level=base_level,
                        algorithm_revision=current_algorithm_revision,
                    )
                    if candidate_runtime.directory is None:
                        raise RuntimeError("pending_runtime_checkpoint_directory_missing")
                    _write_verified_unpublished_outcome(
                        Path(candidate_runtime.directory),
                        identity=candidate_runtime.identity,
                        binding=candidate_runtime.binding,
                        outcome=candidate_outcome,
                        validation=candidate_validation,
                    )
                    recovery_chain.append(candidate_runtime.identity)
                    runtime_recovery_checkpoint_dirs.append(Path(candidate_runtime.directory))

                    candidate_next_state = candidate_outcome.get("next_state")
                    append_validation = validate_same_level_state(
                        candidate_next_state,
                        pinned_rows,
                        symbol=symbol,
                        base_level=base_level,
                        algorithm_revision=current_algorithm_revision,
                        output_scope=MT5_L2_OUTPUT_SCOPE,
                    )
                    live_tail_transition = _runtime_same_count_live_tail_transition(
                        append_validation,
                        candidate_snapshot,
                        search_input_snapshot,
                        base_level=base_level,
                    )
                    if (
                        not bool(append_validation.get("valid"))
                        and live_tail_transition is None
                    ):
                        raise RuntimeError(
                            "pending_runtime_snapshot_append_source_invalid:"
                            + str(append_validation.get("reason") or "unknown")
                        )
                    requires_recompute = bool(
                        append_validation.get("append_only")
                    ) or bool(
                        (live_tail_transition or {}).get("requires_recompute")
                    )
                    if not requires_recompute:
                        outcome = candidate_outcome
                    else:
                        from chan_recursive_engine.pipeline.frozen_pending_incremental import (
                            PENDING_ONLY_POLICY,
                            prepare_unpublished_baseline,
                        )
                        current_baseline = tail_scope_baseline
                        current_unpublished_proof = None
                        current_unpublished_rows = None
                        if str(candidate_next_state.get("processing_policy") or "") != PENDING_ONLY_POLICY:
                            formal_identity = (
                                {
                                    "kind": "cold_full_no_formal",
                                    "baseline_manifest_revision": "",
                                }
                                if candidate_mode == "cold_full"
                                else {
                                    "kind": "rule_change_rebaseline",
                                    "baseline_manifest_revision": str(
                                        (rule_change_plan or {}).get(
                                            "verified_baseline_manifest_revision"
                                        )
                                        or ""
                                    ),
                                    "receipt_revision": str(
                                        (rule_change_plan or {}).get(
                                            "previous_receipt_revision"
                                        )
                                        or ""
                                    ),
                                }
                            )
                            current_unpublished_proof = prepare_unpublished_baseline(
                                candidate_outcome,
                                candidate_rows,
                                symbol=symbol,
                                base_level=base_level,
                                algorithm_revision=current_algorithm_revision,
                                mode=candidate_mode,
                                scope_binding=candidate_scope,
                                formal_baseline_identity=formal_identity,
                            )
                            current_baseline = candidate_outcome["bundle"]
                            current_unpublished_rows = candidate_rows
                        elif candidate_next_state.get("unpublished_baseline_binding"):
                            if search_mode in {"cold_full", "rebaseline"}:
                                if candidate_unpublished_proof is None:
                                    raise RuntimeError(
                                        "pending_runtime_unpublished_parent_proof_missing"
                                    )
                                formal_identity = (
                                    {
                                        "kind": "cold_full_no_formal",
                                        "baseline_manifest_revision": "",
                                    }
                                    if search_mode == "cold_full"
                                    else {
                                        "kind": "rule_change_rebaseline",
                                        "baseline_manifest_revision": str(
                                            (rule_change_plan or {}).get(
                                                "verified_baseline_manifest_revision"
                                            )
                                            or ""
                                        ),
                                        "receipt_revision": str(
                                            (rule_change_plan or {}).get(
                                                "previous_receipt_revision"
                                            )
                                            or ""
                                        ),
                                    }
                                )
                                current_unpublished_proof = prepare_unpublished_baseline(
                                    candidate_outcome,
                                    candidate_rows,
                                    symbol=symbol,
                                    base_level=base_level,
                                    algorithm_revision=current_algorithm_revision,
                                    mode="incremental",
                                    scope_binding=candidate_scope,
                                    formal_baseline_identity=formal_identity,
                                    parent_proof=candidate_unpublished_proof,
                                )
                                current_baseline = candidate_outcome["bundle"]
                                current_unpublished_rows = candidate_rows
                            else:
                                current_baseline = None
                        current_budget = _remaining_budget()
                        if current_budget <= 0.0:
                            raise RuntimeBudgetIncomplete(
                                "pending_runtime_snapshot_before_current_append",
                                str(candidate_runtime.directory),
                                reason="job_budget_exhausted",
                            )
                        current_scope_binding = {
                            **scope_binding,
                            "formal_previous_state_revision": str(
                                (previous_state or {}).get("revision") or ""
                            ),
                            "previous_state_revision": str(
                                candidate_next_state.get("revision") or ""
                            ),
                            "parent_snapshot_identity": candidate_runtime.identity,
                            "intermediate_state_revision": str(
                                candidate_next_state.get("revision") or ""
                            ),
                        }
                        with use_cold_full_initialization(
                            enabled=False
                        ), use_rule_change_rebaseline(enabled=False):
                            with use_search_runtime(
                                input_rows=search_input_snapshot,
                                algorithm_revision=current_algorithm_revision,
                                mode="incremental",
                                scope_binding=current_scope_binding,
                                budget_seconds=current_budget,
                                checkpoint_root=checkpoint_root,
                                observer=_search_observer,
                            ) as current_runtime:
                                outcome = _compute_authoritative(
                                    pinned_rows,
                                    state=candidate_next_state,
                                    full=False,
                                    baseline=current_baseline,
                                    window_start=incremental_window_start,
                                    baseline_proof=frozen_baseline_proof,
                                    unpublished_proof=current_unpublished_proof,
                                    unpublished_input_rows=current_unpublished_rows,
                                )
                        current_validation = _validate_unpublished_runtime_outcome(
                            outcome,
                            input_rows=pinned_rows,
                            symbol=symbol,
                            base_level=base_level,
                            algorithm_revision=current_algorithm_revision,
                        )
                        if current_runtime.directory is None:
                            raise RuntimeError("pending_runtime_checkpoint_directory_missing")
                        _write_verified_unpublished_outcome(
                            Path(current_runtime.directory),
                            identity=current_runtime.identity,
                            binding=current_runtime.binding,
                            outcome=outcome,
                            validation=current_validation,
                        )
                        recovery_chain.append(current_runtime.identity)
                        runtime_recovery_checkpoint_dirs.append(Path(current_runtime.directory))
                    diagnostics = dict(outcome.get("diagnostics") or {})
                    diagnostics["runtime_snapshot_recovery"] = {
                        "status": "old_snapshot_completed_then_current_append",
                        "checkpoint_chain": list(dict.fromkeys(recovery_chain)),
                        "append_only": bool(append_validation.get("append_only")),
                        "transition_kind": str(
                            (live_tail_transition or {}).get("transition_kind") or ""
                        ),
                        "requires_recompute": requires_recompute,
                        "formal_state_revision": str((previous_state or {}).get("revision") or ""),
                    }
                    outcome["diagnostics"] = diagnostics
                else:
                    scope_binding["formal_previous_state_revision"] = str(
                        (previous_state or {}).get("revision") or ""
                    )
                    with use_search_runtime(
                        input_rows=search_input_snapshot,
                        algorithm_revision=current_algorithm_revision,
                        mode=search_mode,
                        scope_binding=scope_binding,
                        budget_seconds=budget_seconds,
                        checkpoint_root=checkpoint_root,
                        observer=_search_observer,
                    ) as current_runtime:
                        outcome = _compute_authoritative(
                            pinned_rows,
                            state=previous_state,
                            full=effective_force_full,
                            baseline=tail_scope_baseline,
                            window_start=incremental_window_start,
                            baseline_proof=frozen_baseline_proof,
                        )
                    if current_runtime.directory is not None:
                        runtime_recovery_checkpoint_dirs.append(Path(current_runtime.directory))
                    if search_mode == "incremental":
                        current_validation = _validate_unpublished_runtime_outcome(
                            outcome,
                            input_rows=pinned_rows,
                            symbol=symbol,
                            base_level=base_level,
                            algorithm_revision=current_algorithm_revision,
                        )
                        if current_runtime.directory is not None:
                            _write_verified_unpublished_outcome(
                                Path(current_runtime.directory),
                                identity=current_runtime.identity,
                                binding=current_runtime.binding,
                                outcome=outcome,
                                validation=current_validation,
                            )
    _record_sidepath_stage(
        sidepath_stage_timing,
        "authoritative_outcome",
        authoritative_started,
    )
    update_mode_value = str(outcome.get("update_mode") or update_mode or "full_recompute")
    requires_full_audit = bool(outcome.get("requires_full_audit"))
    if rule_change_rebaseline and not requires_full_audit:
        raise RuntimeError("rule_change_rebaseline_requires_full_audit")
    if initializing_formal_baseline and not requires_full_audit:
        raise RuntimeError("Initial formal baseline requires a full audited computation")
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
        if (proof_valid and stored_market_input_revision == current_market_input_revision
                and _bsp_receipt_rules_are_current(receipt)):
            return _build_sidepath_cache_hit_result(
                engine=engine,
                authoritative=authoritative,
                l0_count=len(l0_segments),
                symbol_dir=symbol_dir,
                mt5_dir=mt5_dir,
                stub=stub,
                official_manifest=official_manifest,
                current_state=current_state,
                receipt=receipt,
                current_market_input_revision=current_market_input_revision,
                state_path=state_path,
                incremental_diagnostics=dict(outcome.get("diagnostics") or {}),
                sidepath_stage_timing=sidepath_stage_timing,
                contract_validation_calls=contract_validation_counter[0],
            )
        if stored_market_input_revision and stored_market_input_revision != current_market_input_revision:
            update_mode_value = "structure_noop_market_refresh"
        else:
            update_mode_value = "structure_noop_republish"
        requires_full_audit = False
    next_state_payload = dict(outcome.get("next_state") or {})
    next_state_payload["rule_source_revision"] = sidepath_rule_revision(output_scope=MT5_L2_OUTPUT_SCOPE)
    next_state_to_commit = bind_market_input_revision(
        next_state_payload,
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
            and compact_manifest.get("output_scope") == MT5_L2_OUTPUT_SCOPE
            and compact_manifest.get("algorithm_revision") == current_algorithm_revision
        )
        if compact_input_matches:
            _report_stage("compact_contract_validation")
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
    if (
        raw_manifest.get("output_scope") != MT5_L2_OUTPUT_SCOPE
        or next_state_to_commit.get("output_scope") != MT5_L2_OUTPUT_SCOPE
    ):
        raise RuntimeError("mt5_publication_output_scope_mismatch")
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
    if initializing_formal_baseline:
        raw_manifest["baseline_initialization"] = "cold_full_current_input"
    if rule_change_rebaseline:
        raw_manifest["baseline_initialization"] = "rule_change_full_history_rebaseline"
        raw_manifest["rule_change_rebaseline"] = {
            key: value for key, value in rule_change_plan.items()
            if key != "verified_required_files"
        }
    raw_bundle["manifest"] = raw_manifest
    bundle = prepare_official_same_level_bundle(raw_bundle)
    _report_stage("contract_validation")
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
        diagnostic_path = _contract_failure_diagnostic_path(symbol_dir, stub)
        diagnostic_write_error = ""
        try:
            _atomic_write_json_file(
                diagnostic_path,
                _contract_failure_diagnostic_payload(
                    bundle=bundle,
                    outcome=outcome,
                    validation=validation,
                    symbol=symbol,
                    base_level=base_level,
                    stub=stub,
                    current_input_revision=current_input_revision,
                    current_market_input_revision=current_market_input_revision,
                    previous_state=previous_state,
                    next_state=next_state_to_commit,
                    tail_scope_baseline=tail_scope_baseline,
                    update_mode=update_mode_value,
                    requires_full_audit=requires_full_audit,
                    initializing_formal_baseline=initializing_formal_baseline,
                    bundle_source=bundle_source,
                ),
            )
        except Exception as exc:
            # Diagnostic persistence is best effort and must never replace the
            # authoritative contract failure with an observability exception.
            diagnostic_write_error = f"{type(exc).__name__}: {exc}"
        if callable(_progress_callback):
            try:
                _progress_callback(
                    "sidepath_contract_failure_diagnostic",
                    diagnostic_path=(str(diagnostic_path) if not diagnostic_write_error else ""),
                    diagnostic_write_error=diagnostic_write_error,
                    validation_errors=[
                        str(item) for item in validation.get("errors") or []
                    ],
                    sidepath_stage_timing=dict(sidepath_stage_timing),
                )
            except Exception:
                pass
        if klines:
            # Validation failures are not publications.  They *are* a causal
            # continuity barrier: the closed clock and cancelled setups must
            # survive the failed invocation so a later prefix cannot bridge
            # across it.  Observer files are built in a private stage and the
            # transaction commits only BSP/MACD state; no bundle, MT5 file,
            # sidepath state, or receipt is touched.
            online_state_path = symbol_dir / f"{stub}_bsp_online_state.json"
            macd_state_path = symbol_dir / f"{stub}_bsp_macd_early_warning_state.json"
            prewatch_state_path = symbol_dir / f"{stub}_bsp_prewatch_state.json"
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
            blocked_tx = SidepathPublicationTransaction(
                symbol_dir, stub=stub, label="blocked_barrier"
            )
            try:
                # Keep the structural checkpoint provable, but never resume a
                # legacy setup or alert after a failed authoritative publication.
                blocked_online_state = {
                    "schema_version": "chan_live_bsp_continuity_v1",
                    "observation_status": "blocked",
                    "observation_reason": blocked_bundle["reason"],
                    "pending_blocked_gap_recovery": True,
                }
                blocked_macd_state = _retired_mt5_advisory(
                    "chan_bsp_macd_early_warning_state_v1", symbol, base_level
                )
                blocked_prewatch_state = _retired_mt5_advisory(
                    "chan_bsp_macd_prewatch_warning_state_v1", symbol, base_level
                )
                barrier_proof_kwargs = {}
                if os.environ.get("CHAN_INCREMENTAL_SCOPE", "").strip().lower() == "pending_only":
                    success_receipt = _load_json_object(_publication_receipt_path(symbol_dir, stub)) or {}
                    if _receipt_is_trusted(success_receipt):
                        barrier_proof_kwargs = {
                            "supplemental_proof_path": symbol_dir / f"{stub}_pending_blocked_barrier_receipt.json",
                            "supplemental_proof_context": {
                                "publication_receipt_revision": str(success_receipt["self_revision"]),
                                "manifest_revision": str(success_receipt.get("manifest_revision") or ""),
                                "state_revision": str(success_receipt.get("state_revision") or ""),
                                "generation": str(success_receipt.get("generation") or ""),
                                "blocked_snapshot_revision": str(blocked_bundle["snapshot_revision"]),
                            },
                        }
                blocked_tx.commit_blocked_barrier(
                    online_state=blocked_online_state,
                    online_state_path=online_state_path,
                    macd_state=blocked_macd_state,
                    macd_state_path=macd_state_path,
                    prewatch_state=blocked_prewatch_state,
                    prewatch_state_path=prewatch_state_path,
                    **barrier_proof_kwargs,
                )
            except Exception:
                # ``commit_blocked_barrier`` already preserves rollback
                # evidence when a rename/rollback fault occurs.  Do not issue
                # a second abort that could erase or mask that recovery state.
                if (not blocked_tx.closed and not blocked_tx.recovery_required
                    and not getattr(blocked_tx, "committed", False)):
                    blocked_tx.abort()
                raise
        diagnostic_status = (
            f"diagnostic: {diagnostic_path}"
            if not diagnostic_write_error
            else f"diagnostic write failed: {diagnostic_write_error}"
        )
        error = SidepathContractFailure(
            "sidepath contract validation failed: "
            f"{errors or 'unknown validation error'}; {diagnostic_status}"
        )
        if rule_change_rebaseline and not diagnostic_write_error:
            if frontier_wait_binding is not None:
                waiting = create_rebaseline_waiting(
                    error,
                    outcome=outcome,
                    validation=validation,
                    binding=frontier_wait_binding,
                    previous_state=previous_state,
                    checkpoint_verified=pending_checkpoint_verified,
                    checkpoint_paths=waiting_checkpoint_paths,
                    checkpoint_path=waiting_state_path,
                    market_revision=current_market_input_revision,
                )
                if waiting is not None:
                    raise waiting from error
            _remember_frontier_wait(error)
        raise error

    contract_proof = ValidatedSidepathContractProof.from_validation(
        bundle,
        validation,
    )
    rule_change_archive = (
        _archive_rule_change_checkpoint(
            symbol_dir=symbol_dir, mt5_dir=mt5_dir, stub=stub, plan=rule_change_plan,
        ) if rule_change_rebaseline else None
    )

    state_stage_dir = symbol_dir / f".{stub}.production_state_stage.{os.getpid()}"
    if state_stage_dir.exists():
        shutil.rmtree(state_stage_dir, ignore_errors=True)
    state_stage_dir.mkdir(parents=True, exist_ok=True)
    online_state_path = symbol_dir / f"{stub}_bsp_online_state.json"
    previous_online = _load_json_object(online_state_path) or {}
    online_state_stage_path = state_stage_dir / online_state_path.name
    rule_revision = _fractal_signal_revision()
    macd_early_warning_state_path = symbol_dir / f"{stub}_bsp_macd_early_warning_state.json"
    macd_early_warning_stage_path = _stage_state_path(
        macd_early_warning_state_path, state_stage_dir
    )
    macd_prewatch_state_path = symbol_dir / f"{stub}_bsp_prewatch_state.json"
    macd_prewatch_stage_path = _stage_state_path(macd_prewatch_state_path, state_stage_dir)
    fractal_state_path = symbol_dir / f"{stub}_fractal_bsp_state.json"
    fractal_state_stage_path = _stage_state_path(fractal_state_path, state_stage_dir)
    fractal_display_path = symbol_dir / f"{stub}_fractal_bsp.json"
    fractal_display_stage_path = state_stage_dir / fractal_display_path.name
    audit_stage_dir = state_stage_dir / SIDEPATH_AUDIT_DIRNAME
    _report_stage("audit_stage")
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
    def _stage_write(path: Path, payload: Mapping[str, Any]) -> None:
        try:
            _atomic_write_json_file(path, dict(payload))
        except Exception:
            shutil.rmtree(state_stage_dir, ignore_errors=True)
            raise

    _report_stage("signal_payloads")
    started = time.perf_counter()
    try:
        from mt5_sync_support.native_evidence import (
            resolve_native_evidence, cached_native_evidence, active_native_start, recover_short_window,
        )
        proven_klines = klines or ()
        native = resolve_native_evidence(
            terminal_source=terminal_source, klines=proven_klines, base_level=base_level,
            symbol_dir=symbol_dir, stub=stub, market_input_revision=current_market_input_revision,
            min_segments=16, preserve_full_current=terminal_source is not None,
        ) if _closed_klines_proven else None
        live_args = dict(
            bundle=bundle, klines=proven_klines, closed_prefix_proven=_closed_klines_proven,
            prior=_load_json_object(fractal_state_path) or {},
            symbol=symbol, base_level=base_level,
            allow_alerts=not (effective_force_full or rule_change_rebaseline
                             or previous_online.get("pending_blocked_gap_recovery")),
        )
        live = build_live_publication(native=native, **live_args)
        recovered = recover_short_window(
            native, live.get("snapshot") or {}, closed_rows=proven_klines, base_level=base_level,
            loader=_native_history_loader if _closed_klines_proven else None,
        )
        if recovered is not native:
            # Only the final observation reaches the journal, display or alert paths.
            native = recovered
            live = build_live_publication(native=native, **live_args)
        fractal_display = live["display"]
        signal_bundle = live["signal_bundle"]
        online_state = live["continuity"]
        if native:
            earliest_native_time = active_native_start(live.get("snapshot") or {})
            online_state["cached_native_evidence"] = cached_native_evidence(
                native,
                current_market_input_revision,
                min_segments=16,
                earliest_time=earliest_native_time or None,
            )
        _stage_write(fractal_state_stage_path, live["state"])
        _stage_write(fractal_display_stage_path, fractal_display)
        _stage_write(online_state_stage_path, online_state)
        _stage_write(state_stage_dir / f"{stub}_live_bsp.json", live["snapshot"])
        macd_early_warning_state = _retired_mt5_advisory(
            "chan_bsp_macd_early_warning_state_v1", symbol, base_level
        )
        macd_prewatch_state = _retired_mt5_advisory(
            "chan_bsp_macd_prewatch_warning_state_v1", symbol, base_level
        )
        _stage_write(macd_early_warning_stage_path, macd_early_warning_state)
        _stage_write(macd_prewatch_stage_path, macd_prewatch_state)
    except Exception:
        shutil.rmtree(state_stage_dir, ignore_errors=True)
        raise
    finally:
        _record_sidepath_stage(sidepath_stage_timing, "bsp_event_build", started)
    signal_payloads = {"bsp_events": signal_bundle["bsp_events"]}

    # Every observer/state/snapshot write remains in the private stage until
    # local and MT5 publication succeeds.  This is the production transaction
    # boundary: a failed publisher cannot advance any next-cycle cursor.
    _report_stage("state_prepare")
    sidepath_state_stage_path = _stage_state_path(state_path, state_stage_dir)
    snapshot_path = symbol_dir / f"{stub}_market_structure_snapshot.json"
    snapshot_stage_path = _stage_state_path(snapshot_path, state_stage_dir)
    market_structure_snapshot = live["snapshot"]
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
    group_decision_committed = False
    publication: Mapping[str, Any]
    try:
        _report_stage("official_publish")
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
            publication_journal = dict(raw_publication_journal)
            transaction_group = publication_journal.get("transaction_group")
            transaction = commit_journal.get("transaction")
            if isinstance(transaction_group, Mapping) and isinstance(
                transaction, SidepathPublicationTransaction
            ):
                transaction.bind_transaction_group(transaction_group)

        if isinstance(publication_journal, dict):
            display_path = _stage_retired_nesting_display(
                last_clock=online_state.get("last_clock") or {}, rule_revision=rule_revision,
                mt5_dir=mt5_dir, stub=stub, publication_journal=publication_journal, symbol=symbol,
            )
            if isinstance(publication, dict):
                publication.setdefault("mt5_published_paths", {})["live_nesting"] = str(display_path)

        from mt5_sync_support.fractal_publication import stage_fractal_bsp_display
        if not isinstance(publication_journal, dict):
            raise RuntimeError("formal fractal display transaction group is unavailable")
        mt5_fractal_path = stage_fractal_bsp_display(
            display=fractal_display, mt5_dir=mt5_dir, stub=stub,
            publication_journal=publication_journal,
            source_generation_revision=str((bundle.get("mt5_generation") or {}).get("revision") or ""),
            symbol=symbol, base_level=base_level,
        )
        if isinstance(publication, dict):
            display_paths = publication.setdefault("mt5_published_paths", {})
            display_paths["fractal_bsp"] = str(mt5_fractal_path)
            display_paths["bsp_chart"] = str(Path(mt5_dir) / f"{stub}_bsp_chart.json")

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
                (fractal_state_stage_path, fractal_state_path),
                (fractal_display_stage_path, fractal_display_path),
                (state_stage_dir / f"{stub}_live_bsp.json", symbol_dir / f"{stub}_live_bsp.json"),
                (sidepath_state_stage_path, state_path),
                (snapshot_stage_path, snapshot_path),
            ]
        )
        _report_stage("state_commit")
        _commit_staged_files(commit_journal, staged_pairs)
        _report_stage("receipt")
        receipt_started = time.perf_counter()
        receipt_path = _publication_receipt_path(symbol_dir, stub)
        receipt_payload = _build_publication_receipt(
            signal_evidence_pending=signal_bundle.get("signal_status") == "warning",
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
        transaction_group = (
            publication_journal.get("transaction_group")
            if isinstance(publication_journal, Mapping)
            else None
        )
        if isinstance(transaction_group, Mapping):
            # One durable decision covers official local/MT5 output plus the
            # audit, state, observer cursors and publication receipt.
            commit_transaction_group(transaction_group)
            group_decision_committed = True
        _record_sidepath_stage(sidepath_stage_timing, "receipt", receipt_started)
    except Exception:
        if not group_decision_committed:
            _rollback_commit_journal(commit_journal)
            _rollback_publication_journal(publication_journal)
        raise
    else:
        _report_stage("cleanup")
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
        "local:live_bsp": str(symbol_dir / f"{stub}_live_bsp.json"),
    }
    receipt_path = _publication_receipt_path(symbol_dir, stub)
    if receipt_path.is_file():
        published_paths["local:publication_receipt"] = str(receipt_path)
    for checkpoint_dir in dict.fromkeys(runtime_recovery_checkpoint_dirs):
        try:
            _atomic_write_json_file(
                checkpoint_dir / "consumed.json",
                {
                    "schema_version": "sidepath_runtime_checkpoint_consumed_v1",
                    "current_input_revision": current_input_revision,
                    "state_revision": str(next_state_to_commit.get("revision") or ""),
                    "publication_receipt_revision": str(
                        (receipt_payload or {}).get("self_revision")
                        if isinstance(receipt_payload, Mapping)
                        else ""
                    ),
                },
            )
        except OSError:
            # A committed formal publication changes the state revision and
            # already prevents this checkpoint from matching another cycle.
            pass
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
        "rule_change_rebaseline": bool(rule_change_rebaseline),
        "rule_change_archive": str(rule_change_archive or ""),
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
    terminal_source: Mapping[str, Any] | None = None,
    bsp_expire_minutes: int = 30,
    update_mode: str | None = None,
    force_full: bool = False,
    previous_state: Mapping[str, Any] | None = None,
    kline_snapshot: Any | None = None,
    _closed_klines_proven: bool = False,
    incremental_window_start: str | None = None,
    rule_change_rebaseline: bool = False,
    _runtime_guard: SidepathRuntimeGuard | None = None,
    _search_runtime_options: Mapping[str, Any] | None = None,
    _progress_callback=None,
    _native_history_loader=None,
) -> dict[str, Any]:
    """Validate the mode before recovering under the per-stub guard."""

    mode = resolve_higher_level_engine(mode)
    resolved_symbol_dir = Path(symbol_dir)
    resolved_mt5_dir = Path(mt5_dir)
    guard = _runtime_guard
    owned_guard = guard is None
    if guard is None:
        guard = SidepathRuntimeGuard.create(resolved_symbol_dir, resolved_mt5_dir, str(stub))
        guard.acquire()
    else:
        if not isinstance(guard, SidepathRuntimeGuard):
            raise RuntimeError("invalid sidepath runtime guard")
        guard.assert_scope(resolved_symbol_dir, str(stub))
    primary_error: BaseException | None = None
    initialization_state = "unknown"
    try:
        if guard.recovery_summary is None:
            if not owned_guard:
                raise RuntimeError(
                    "sidepath runtime guard recovery is required before state read"
                )
            guard.recover_and_validate(
                resolved_symbol_dir,
                str(stub),
            )
        else:
            assert_recovery_summary_clean(guard.recovery_summary)
        # Official MT5 files live on a separate volume/root and own their WAL
        # there.  Recover it under the same per-stub runtime guard before any
        # prior state is trusted or a new generation is computed.
        mt5_recovery = recover_incomplete_sidepath_transactions(
            resolved_mt5_dir,
            stub=str(stub),
        )
        assert_recovery_summary_clean(mt5_recovery)
        summary = _load_json_object(resolved_symbol_dir / f"{stub}_cache_summary.json") or {}
        prior_state = (
            dict(previous_state)
            if isinstance(previous_state, Mapping)
            else _load_sidepath_state(resolved_symbol_dir, str(stub)) or {}
        )
        prior_l2 = list(
            (((prior_state.get("levels") or {}).get("L2") or {}).get("segments") or [])
        )
        initialization = classify_formal_initialization_state(
            symbol_dir=resolved_symbol_dir,
            mt5_dir=resolved_mt5_dir,
            stub=str(stub),
            cache_present=bool(int(summary.get("total_rows") or 0)),
            previous_l2_segments=prior_l2,
        )
        initialization_state = str(initialization["state"])
        if initialization_state == DAMAGED_FORMAL_HISTORY:
            issues = ",".join(initialization.get("issues") or ["unknown"])
            error = RuntimeError(f"damaged_formal_history_recovery_forbidden:{issues}")
            error.failure_class = "corrupt_formal_state"
            error.initialization = initialization
            raise error
        if open_initialization_failure_id(resolved_symbol_dir, str(stub)):
            try:
                append_initialization_event(
                    resolved_symbol_dir,
                    str(stub),
                    event="recovery_started",
                    stage="sidepath_l0_to_l4",
                    initialization_state=initialization_state,
                )
            except OSError:
                pass
        result = _run_sidepath_high_level_unlocked(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            stub=stub,
            symbol_dir=resolved_symbol_dir,
            mt5_dir=resolved_mt5_dir,
            mode=mode,
            klines=klines,
            terminal_source=terminal_source,
            bsp_expire_minutes=bsp_expire_minutes,
            update_mode=update_mode,
            force_full=force_full,
            previous_state=previous_state,
            kline_snapshot=kline_snapshot,
            _closed_klines_proven=_closed_klines_proven,
            incremental_window_start=incremental_window_start,
            rule_change_rebaseline=rule_change_rebaseline,
            _search_runtime_options=_search_runtime_options,
            _progress_callback=_progress_callback,
            _native_history_loader=_native_history_loader,
        )
        try:
            recover_initialization_failures(
                resolved_symbol_dir,
                str(stub),
                stage="sidepath_publication_committed",
                initialization_state=initialization_state,
                details={"status": str(result.get("status") or "")},
            )
        except OSError:
            pass
        result["initialization_state"] = initialization_state
        try:
            clear_waiting(resolved_symbol_dir / SIDEPATH_FAILURE_DIAGNOSTICS_DIRNAME / f"{stub}_market_frontier_wait_state.json")
        except OSError as cleanup_error:
            result["waiting_state_cleanup_warning"] = str(cleanup_error)
        return result
    except MarketFrontierWaiting as exc:
        # A verified observation is not a failed initialization/publication.
        primary_error = exc
        raise
    except BaseException as exc:
        primary_error = exc
        try:
            recorded = append_initialization_event(
                resolved_symbol_dir,
                str(stub),
                event="failed",
                stage="sidepath_l0_to_l4",
                initialization_state=initialization_state,
                exception=exc,
            )
            setattr(exc, "initialization_failure_id", recorded.get("failure_id"))
        except OSError as journal_error:
            try:
                exc.add_note(f"initialization journal write failed: {journal_error}")
            except Exception:
                pass
        raise
    finally:
        if owned_guard:
            try:
                guard.release()
            except BaseException as release_error:
                if isinstance(primary_error, MarketFrontierWaiting):
                    raise release_error from primary_error
                if primary_error is not None:
                    try:
                        primary_error.add_note(
                            f"sidepath guard release failed: {release_error}"
                        )
                    except Exception:
                        pass
                else:
                    raise


__all__ = [
    "AUTHORITATIVE_ENGINE_BY_MODE",
    "HIGHER_LEVEL_ENGINES",
    "REPO_ROOT",
    "SIDEPATH_AUDIT_DIRNAME",
    "SidepathContractFailure",
    "SUPPORTED_LEVELS",
    "VER5_SRC",
    "ValidatedSidepathContractProof",
    "build_sidepath_signal_payloads",
    "canonical_market_input_revision",
    "publish_official_same_level_bundle",
    "resolve_higher_level_engine",
    "run_sidepath_high_level",
]
